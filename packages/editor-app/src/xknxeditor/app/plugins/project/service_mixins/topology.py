import functools
from collections.abc import (
    Callable,
    Collection,
)
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.concurrency import (
    io_guarded,
    revision_cached,
)
from xknxeditor.app.device import (
    Device,
    device_label,
)
from xknxeditor.app.hardware_text import bus_load_text, current_text
from xknxeditor.app.plugins.project.medium_text import (
    medium_error_text,
    segment_display_name,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.project_info import (
    _INSTALLATION,
)
from xknxeditor.app.plugins.project.service_mixins.views import RouteCoupler
from xknxeditor.proj import (
    AdditionalAddressError,
)
from xknxeditor.proj.core.addressing import (
    parse_ia,
)
from xknxeditor.proj.core.bus_load import BusCurrents, BusLoad, Hardware
from xknxeditor.proj.core.coupler_rules import (
    COUPLER_MASKS,
    CouplerDevice,
    PlacementRules,
    couples_line,
    has_medium_on_both_sides,
)
from xknxeditor.proj.core.medium import (
    IP_ROUTER_MASKS,
    MEDIUM_RF,
    MEDIUM_TP,
    MediumError,
    medium_name,
)
from xknxeditor.proj.models import Segment as SegmentRow

if TYPE_CHECKING:
    from xknxeditor.proj.models import Device as DeviceRow

__all__ = [
    "RouteCoupler",
    "TopologyMixin",
    "_Area",
    "_Line",
    "_Segment",
    "_line_of",
    "_program_options",
    "additional_address_error_text",
    "line_display_name",
]


class SegmentGone(ValueError):
    """The segment a device is to be moved to is not in the project (any more)."""


def additional_address_error_text(exc: AdditionalAddressError) -> str:
    """The message shown for a rejected additional individual address."""
    if exc.kind == AdditionalAddressError.NOT_ENOUGH:
        return S.ADDITIONAL_ADDRESSES_NOT_ENOUGH
    if exc.kind == AdditionalAddressError.OTHER_LINE:
        return S.ADDITIONAL_ADDRESS_OTHER_LINE.format(line=exc.address)
    if exc.kind == AdditionalAddressError.IN_USE:
        return S.ADDITIONAL_ADDRESS_IN_USE.format(address=exc.address)
    if exc.kind == AdditionalAddressError.NO_LINE:
        return S.ADDITIONAL_ADDRESS_NO_LINE
    return S.ADDITIONAL_ADDRESS_INVALID


def line_display_name(area_number: int, line: "_Line") -> str:
    """A line's name; one without a name is called after its medium ("IP backbone line", "TP
    main line", "TP line")."""
    if line.name:
        return line.name
    if line.line_number != 0:
        text = S.LINE_NAME
    else:
        text = S.BACKBONE_LINE_NAME if area_number == 0 else S.MAIN_LINE_NAME
    return text.format(medium=medium_name(line.medium_type)).strip()


@dataclass
class _Area:
    id: int
    area_number: int
    name: str
    description: str = ""


def _line_of(line: Any) -> "_Line":
    """A line of the topology (a ``Line`` row) with its medium and its sub-segments."""
    ordered = sorted(line.segments, key=lambda s: (s.number, s.id))
    return _Line(
        id=line.id,
        area_id=line.area_id,
        line_number=line.address,
        name=line.name,
        description=line.description,
        medium_type=ordered[0].medium_type if ordered else MEDIUM_TP,
        domain_address=ordered[0].domain_address if ordered else None,
        bus_access=ordered[0].bus_access if ordered else None,
        segments=[
            _Segment(
                id=s.id,
                line_id=line.id,
                number=s.number,
                name=s.name,
                medium_type=s.medium_type,
                description=s.description,
                domain_address=s.domain_address,
            )
            for s in ordered[1:]
        ],
        main_segment_id=ordered[0].id if ordered else None,
    )


@dataclass
class _Segment:
    id: int
    line_id: int
    number: int
    name: str
    medium_type: str
    description: str = ""
    domain_address: int | None = None


@dataclass
class _Line:
    id: int
    area_id: int
    line_number: int
    name: str
    description: str = ""
    # Its main segment's medium, domain address and bus connection, the line's.
    medium_type: str = MEDIUM_TP
    domain_address: int | None = None
    bus_access: dict[str, str] | None = None
    # Its sub-segments, in their order (the main segment is not among them).
    segments: list[_Segment] = field(default_factory=list[_Segment])
    main_segment_id: int | None = None


def _program_options(device: Device | None) -> Any:
    """The ``Static/Options`` of the device's application program, or ``None``."""
    if device is None or device.app is None:
        return None
    static = getattr(device.app.program, "static", None)
    return getattr(static, "options", None)


@dataclass(frozen=True)
class UnderpoweredSegment:
    """A segment that gets less bus current than its devices need: its line, its ``label`` as the
    Topology shows it ("1.1 Name") and the currents."""

    line_id: int
    segment_id: int
    label: str
    currents: BusCurrents


class TopologyMixin(Declared):
    def create_area(
        self, area_number: int, name: str = "", medium_type: str | None = None
    ) -> int | None:
        """A new area; with ``medium_type`` also its main line of that medium (one undo
        step). Raises ``ValueError`` for a number in use, ``MediumError`` for a medium the
        rules refuse."""
        if self._pid is None:
            return None
        area_id = self._svc.create_area(
            self._pid, _INSTALLATION, area_number, name, medium_type=medium_type
        )
        self._bump()
        return area_id

    def new_line_media(self, area_number: int, line_number: int) -> list[str]:
        """The media a new line ``line_number`` of the area ``area_number`` can have (line 0
        of an area not there yet: a new area's main line)."""
        if self._pid is None:
            return []
        return self._svc.new_line_media(
            self._pid, _INSTALLATION, area_number, line_number
        )

    def remove_area(self, area_id: int, area_number: int = 0, name: str = "") -> None:
        if self._topology_blocked("area", area_id, changes_addresses=True):
            return
        if self._pid is None:
            return
        step = functools.partial(self._svc.remove_area, self._pid, area_id)
        if self._step_blocked(step):
            return
        with self.noticing_outgrown():
            step()
        self._bump()

    def rename_area(self, area_id: int, old_name: str, new_name: str) -> None:
        if self._pid is None or old_name == new_name:
            return
        self._svc.rename_area(self._pid, area_id, new_name)
        self._bump(structural=False)

    def create_line(
        self,
        area_id: int,
        line_number: int,
        name: str = "",
        medium_type: str | None = None,
    ) -> int | None:
        """A new line of ``medium_type`` (by default the one a new line there gets); one undo
        step. Raises ``ValueError`` for a number in use, ``MediumError`` for a medium the rules
        refuse."""
        if self._pid is None:
            return None
        line_id = self._svc.create_line(
            self._pid, area_id, line_number, name, medium_type=medium_type
        )
        self._bump()
        return line_id

    def remove_line(
        self, line_id: int, area_id: int = 0, line_number: int = 0, name: str = ""
    ) -> None:
        if self._topology_blocked("line", line_id, changes_addresses=True):
            return
        if self._pid is None:
            return
        step = functools.partial(self._svc.remove_line, self._pid, line_id)
        if self._step_blocked(step):
            return
        with self.noticing_outgrown():
            step()
        self._bump()

    def rename_line(self, line_id: int, old_name: str, new_name: str) -> None:
        if self._pid is None or old_name == new_name:
            return
        self._svc.rename_line(self._pid, line_id, new_name)
        self._bump(structural=False)

    @io_guarded(dict)
    @revision_cached
    def device_segments(self) -> dict[int, int]:
        """Every device's segment: ``node id -> segment id``."""
        if self._pid is None:
            return {}
        return self._svc.device_segments(self._pid)

    def device_rf_domain_address(self, device: Device) -> bytes | None:
        """The domain address of the KNX RF line or segment ``device`` is on, as its 6 octets;
        ``None`` on any other medium or without a domain address. A sub-segment without one of its
        own has its RF line's."""
        segment_id = self.device_segments().get(device.node_id)
        if segment_id is None:
            return None
        self._ensure_topology_cache()
        for lines in (self._lines_cache or {}).values():
            for line in lines:
                if line.main_segment_id == segment_id:
                    medium, domain = line.medium_type, line.domain_address
                else:
                    segment = next(
                        (s for s in line.segments if s.id == segment_id), None
                    )
                    if segment is None:
                        continue
                    medium, domain = segment.medium_type, segment.domain_address
                    if domain is None and line.medium_type == MEDIUM_RF:
                        domain = line.domain_address
                if medium != MEDIUM_RF or domain is None:
                    return None
                return domain.to_bytes(6, "big")
        return None

    def route_couplers(self) -> list[RouteCoupler]:
        """The couplers frames to a device can pass, as the project has them: every device at
        a line's coupler address ``a.l.0`` (between the area's main line and the line) and at
        an area's ``a.0.0`` (between the backbone and the main line), with the medium of its
        primary side, of its secondary side, whether a download makes it block point-to-point
        and broadcast messages (see :meth:`download_routing_blocking`), and what its product
        supports (see :class:`RouteCoupler`)."""
        if self._pid is None:
            return []
        self._ensure_topology_cache()
        areas = {area.id: area.area_number for area in self._areas_cache or []}
        media: dict[tuple[int, int], str] = {}
        for area_id, lines in (self._lines_cache or {}).items():
            for line in lines:
                media[(areas.get(area_id, 0), line.line_number)] = line.medium_type
        nodes: dict[str, int] = {}
        for node_id, segment_id in self.device_segments().items():
            address = self._device_address(node_id, segment_id)
            if address is not None:
                nodes.setdefault(address, node_id)
        couplers: list[RouteCoupler] = []
        for (area, line), medium in sorted(media.items()):
            if line:
                address = f"{area}.{line}.0"
                primary = media.get((area, 0), MEDIUM_TP)
            elif area:
                address = f"{area}.0.0"
                primary = media.get((0, 0), MEDIUM_TP)
            else:
                continue
            node_id = nodes.get(address)
            if node_id is None:
                continue
            device = self.find_device_by_node_id(node_id)
            blocking = device is not None and bool(
                self.download_routing_blocking(device)
            )
            options = _program_options(device)
            tx, _rx = self._rf_capabilities(node_id)
            couplers.append(
                RouteCoupler(
                    address,
                    primary,
                    medium,
                    blocking,
                    ip_system_broadcast=bool(
                        options is not None and options.supports_ip_system_broadcast
                    ),
                    secure_system_broadcast=bool(
                        device is not None
                        and device.app is not None
                        and device.app.facts.is_secure_enabled
                    ),
                    rf_multi=tx not in (None, "Ready"),
                )
            )
        return couplers

    def _rf_capabilities(self, node_id: int) -> tuple[str | None, str | None]:
        """The RFTxCapabilities and RFRxCapabilities of the device's hardware program."""
        assert self._pid is not None
        try:
            ref = self._svc.device(self._pid, node_id).hardware2program_ref_id
        except KeyError:
            return None, None
        if not ref:
            return None, None
        return self._catalog.rf_capabilities(ref)

    def rf_device_modes(self) -> dict[str, str]:
        """The project's KNX RF Multi devices (whose hardware program's RF capabilities are
        not Ready), by individual address, with the RF mode a media coupler uses towards them:
        ``MultiFast`` for one that receives fast or slow, else ``Ready``."""
        if self._pid is None:
            return {}
        modes: dict[str, str] = {}
        for node_id, segment_id in self.device_segments().items():
            tx, rx = self._rf_capabilities(node_id)
            if tx in (None, "Ready") and rx in (None, "Ready"):
                continue
            address = self._device_address(node_id, segment_id)
            if address is None:
                continue
            modes[address] = "MultiFast" if rx in ("ReadyFast", "Slow") else "Ready"
        return modes

    def device_ip_domain_address(self, device: Device) -> tuple[bytes | None, bool]:
        """The domain address a KNX IP device gets by serial number with its individual
        address, and whether it takes the commissioning as system broadcasts. The domain
        address is the installation's routing multicast address, with the backbone key when
        the device supports KNX IP Secure and the installation routes secured; ``None`` for a
        device that is no IP device or whose IP configuration is not set by the tool."""
        import ipaddress

        from xknxeditor.download.ip_config import DEFAULT_ROUTING_MULTICAST_ADDRESS
        from xknxeditor.download.rf_commissioning import ip_domain_address

        if self._pid is None or device.app is None:
            return None, False
        try:
            ref = self._svc.device(self._pid, device.node_id).hardware2program_ref_id
        except KeyError:
            return None, False
        facts = device.app.facts
        mask = str(facts.mask_version or "")
        if not ref or not (
            self._catalog.hardware_is_ip_enabled(ref)
            or mask.startswith("MV-5")
            or mask == "MV-091A"
        ):
            return None, False
        if self._catalog.ip_config(ref) == "Custom":
            return None, False
        options = _program_options(device)
        secure = facts.is_secure_enabled
        system_broadcast = secure or bool(
            options is not None and options.supports_ip_system_broadcast
        )
        installation = self._svc.installation_attributes(self._pid)
        text = installation.get("IPRoutingMulticastAddress") or (
            DEFAULT_ROUTING_MULTICAST_ADDRESS
        )
        try:
            multicast = ipaddress.IPv4Address(text).packed
        except ValueError:
            return None, False
        backbone = self.secure_backbone() if secure else None
        key = backbone[0] if backbone is not None else None
        return ip_domain_address(multicast, key), system_broadcast

    def serial_number_known(self, device: Device) -> bool:
        """Whether the serial number stored for ``device`` is known to be its own: a KNX IP
        device with KNX IP Secure that was downloaded securely (it uses its Tool Key). Its address
        then goes to it by serial number, also while it is in programming mode."""
        if device.app is None or not device.app.facts.is_secure_enabled:
            return False
        if self.device_ip_domain_address(device)[0] is None:
            return False
        keys = self.device_keys(device)
        return keys is not None and keys.loaded_tool_key is not None

    def _line_of_segment(self, segment_id: int | None) -> tuple[int, _Line] | None:
        """The area number and the line of the segment ``segment_id``."""
        if segment_id is None:
            return None
        self._ensure_topology_cache()
        areas = {area.id: area.area_number for area in self._areas_cache or []}
        for area_id, lines in (self._lines_cache or {}).items():
            for line in lines:
                if segment_id == line.main_segment_id or any(
                    s.id == segment_id for s in line.segments
                ):
                    return areas.get(area_id, 0), line
        return None

    def _device_address(self, node_id: int, segment_id: int | None) -> str | None:
        """The individual address of the device ``node_id`` on ``segment_id``."""
        found = self._line_of_segment(segment_id)
        if found is None or self._pid is None:
            return None
        number = self._svc.device_placement(self._pid, node_id).address
        if number is None:
            return None
        return f"{found[0]}.{found[1].line_number}.{number}"

    def find_line(self, line_id: int) -> _Line | None:
        """The line ``line_id`` with its medium and its sub-segments."""
        found = self.find_topology("line", line_id)
        return found if isinstance(found, _Line) else None

    def find_segment(self, segment_id: int) -> _Segment | None:
        """The sub-segment ``segment_id`` (a line's main segment is the line itself)."""
        self._ensure_topology_cache()
        return next(
            (
                segment
                for lines in (self._lines_cache or {}).values()
                for line in lines
                for segment in line.segments
                if segment.id == segment_id
            ),
            None,
        )

    def add_segment(
        self, line_id: int, name: str | None = None, medium_type: str | None = None
    ) -> int | None:
        """A new sub-segment of the line, of ``medium_type`` (by default the medium a line
        gives a new one); undoable. Raises ``MediumError`` when the line allows none."""
        if self._pid is None:
            return None
        segment_id = self._svc.add_segment(
            self._pid,
            line_id,
            medium_type=medium_type,
            name=name or "",
        )
        self._bump()
        return segment_id

    def remove_segment(self, segment_id: int) -> None:
        """Remove a sub-segment and its devices; undoable."""
        if self._topology_blocked("segment", segment_id, changes_addresses=True):
            return
        if self._pid is None:
            return
        step = functools.partial(self._svc.remove_segment, self._pid, segment_id)
        if self._step_blocked(step):
            return
        with self.noticing_outgrown():
            step()
        self._bump()

    def rename_segment(self, segment_id: int, name: str) -> None:
        segment = self.find_segment(segment_id)
        if self._pid is None or segment is None or segment.name == name:
            return
        self._svc.rename_segment(self._pid, segment_id, name)
        self._bump(structural=False)

    def set_line_medium(self, line_id: int, medium_type: str) -> None:
        """Change a line's medium (its main segment's); undoable. Raises ``MediumError`` when
        the line holds devices or its segments do not allow it."""
        if self._topology_blocked("line", line_id):
            return
        line = self.find_line(line_id)
        if self._pid is None or line is None or line.medium_type == medium_type:
            return
        couplers, ip_routers = self._device_roles()
        self._svc.set_line_medium(
            self._pid,
            line_id,
            medium_type,
            couplers=couplers,
            ip_routers=ip_routers,
            line_names=self._line_names(),
        )
        self._bump()

    def _device_roles(self) -> tuple[set[int], set[int]]:
        """The devices whose hardware is a coupler, and those that are KNXnet/IP routers (by
        their application's mask version), as the catalog knows them."""
        programs = self._svc.device_programs(cast(str, self._pid))
        roles = self._catalog.program_roles(sorted(set(programs.values())))
        couplers = {d for d, p in programs.items() if p in roles and roles[p][0]}
        ip_routers = {
            d
            for d, p in programs.items()
            if p in roles and roles[p][1] in IP_ROUTER_MASKS
        }
        return couplers, ip_routers

    def _line_couplers(self) -> set[int]:
        """The devices whose hardware is a coupler but no segment coupler: a change of their
        individual address takes their group communication's downloaded state too."""
        if self._pid is None:
            return set()
        couplers, _ip_routers = self._device_roles()
        programs = self._svc.device_programs(self._pid)
        return {
            d
            for d in couplers
            if "SegmentCoupler" not in self._catalog.coupler_capabilities(programs[d])
        }

    @io_guarded(lambda: (dict[int, BusLoad](), dict[int, BusLoad]()))
    @revision_cached
    def bus_loads(self) -> "tuple[dict[int, BusLoad], dict[int, BusLoad]]":
        """The devices and the bus current of every line and every segment (by line id and by
        segment id), with the hardware the catalog knows."""
        if self._pid is None:
            return {}, {}
        return self._svc.bus_loads(self._pid, self._hardware())

    def _hardware(self) -> "dict[str, Hardware]":
        """What the catalog tells about the hardware of the project's devices, by program."""
        programs = self._svc.device_programs(cast(str, self._pid))
        power = self._catalog.program_power(sorted(set(programs.values())))
        return {
            program: Hardware(current, power_supply, coupler)
            for program, (current, power_supply, coupler) in power.items()
        }

    def bus_load(self, kind: str, element_id: int) -> BusLoad | None:
        """The devices and the bus current of a line, a segment, an area's main line or the
        backbone; None for other elements."""
        lines, segments = self.bus_loads()
        if kind == "segment":
            return segments.get(element_id)
        if kind in ("area", "backbone"):
            main = self._main_line(element_id)
            return lines.get(main.id) if main is not None else None
        return lines.get(element_id) if kind == "line" else None

    def bus_load_texts(self, kind: str, element_id: int) -> tuple[int, str] | None:
        """The number of devices and the bus current of a line, a segment, an area's main line
        or the backbone, as their details show them; None for other elements."""
        load = self.bus_load(kind, element_id)
        return None if load is None else (load.devices, bus_load_text(load))

    def underpowered_segments(self) -> list[UnderpoweredSegment]:
        """The segments whose devices need more bus current by their product data than the power
        supplies in them give, in the order of the topology."""
        _lines, segments = self.bus_loads()
        out: list[UnderpoweredSegment] = []
        for area in self.get_areas():
            for line in self.get_lines(area.id):
                number = f"{area.area_number}.{line.line_number}"
                named = [
                    (s.id, segment_display_name(s.name, s.medium_type))
                    for s in line.segments
                ]
                if line.main_segment_id is not None:
                    # The tree shows a main line as its area.
                    shown = line if line.line_number else replace(line, name=area.name)
                    name = line_display_name(area.area_number, shown)
                    named.insert(0, (line.main_segment_id, name))
                for segment_id, name in named:
                    load = segments.get(segment_id)
                    if load is not None and load.currents.too_little:
                        out.append(
                            UnderpoweredSegment(
                                line.id, segment_id, f"{number} {name}", load.currents
                            )
                        )
        return out

    def device_bus_current_text(self, node_id: int) -> str:
        """A device's own bus current as its details show it: its hardware's, else the
        estimate it needs on its line; "-" for neither."""
        if self._pid is None:
            return "-"
        try:
            program = self._svc.device_placement(
                self._pid, node_id
            ).hardware2program_ref_id
            power = self._catalog.program_power([program]) if program else {}
            row = power.get(program or "")
            value, estimated = self._svc.device_bus_current(
                self._pid, node_id, Hardware(*row) if row is not None else None
            )
        except KeyError:
            return "-"
        return current_text(value, estimated, S.BUS_CURRENT_ESTIMATED)

    def _line_names(self) -> dict[int, str]:
        """Every line's name as the tree shows it ("IP main line" for an unnamed main line)."""
        return {
            line.id: line_display_name(area.area_number, line)
            for area in self.get_areas()
            for line in self.get_lines(area.id)
        }

    def set_segment_medium(self, segment_id: int, medium_type: str) -> None:
        """Change a sub-segment's medium; undoable. Raises ``MediumError`` when it holds devices
        or its line does not allow it."""
        if self._topology_blocked("segment", segment_id):
            return
        segment = self.find_segment(segment_id)
        if self._pid is None or segment is None or segment.medium_type == medium_type:
            return
        couplers, ip_routers = self._device_roles()
        self._svc.set_segment_medium(
            self._pid,
            segment_id,
            medium_type,
            couplers=couplers,
            ip_routers=ip_routers,
            line_names=self._line_names(),
        )
        self._bump()

    def segment_medium(self, segment_id: int) -> tuple[str, bool] | None:
        """A segment's medium and whether it is its line's main segment; None for no such
        segment. One made since the topology was read, as within a paste, is known too."""
        self._ensure_topology_cache()
        for lines in (self._lines_cache or {}).values():
            for line in lines:
                if line.main_segment_id == segment_id:
                    return line.medium_type, True
                for segment in line.segments:
                    if segment.id == segment_id:
                        return segment.medium_type, False
        if self._pid is None:
            return None
        row = self._svc.row(self._pid, SegmentRow, segment_id)
        if row is None:
            return None
        main = min(row.line.segments, key=lambda s: (s.number, s.id))
        return row.medium_type, row is main

    def _coupler_device(
        self, hardware2program_ref_id: str | None
    ) -> CouplerDevice | None:
        """What the coupler rules need of a device's hardware program; None for a device that
        is neither a coupler nor a KNXnet/IP router (or one the catalog lacks)."""
        if not hardware2program_ref_id:
            return None
        profile = self._catalog.program_media(hardware2program_ref_id)
        roles = self._catalog.program_roles([hardware2program_ref_id]).get(
            hardware2program_ref_id
        )
        if profile is None or roles is None:
            return None
        is_coupler, mask = roles
        if not is_coupler and mask not in IP_ROUTER_MASKS:
            return None
        capabilities = self._catalog.coupler_capabilities(hardware2program_ref_id)
        return CouplerDevice(
            media=frozenset(profile[0]),
            mask=mask,
            is_coupler=is_coupler,
            segment_coupler="SegmentCoupler" in capabilities,
            ip_router=is_coupler
            and self._catalog.hardware_is_ip_enabled(hardware2program_ref_id)
            and self._catalog.ip_config(hardware2program_ref_id) != "Custom",
        )

    def _can_feed_segment(
        self, hardware2program_ref_id: str | None, number: int | None
    ) -> bool:
        """Whether a device with this number can feed the segment it is on, which decides the
        security domains (see :class:`.ga_security.ProjectSecurity`): any device numbered 0, on
        a sub-segment a coupler with any number."""
        if number is None:
            return False
        if number == 0:
            return True
        # With the lock: while another thread has it, the catalog knows no coupler.
        with self._io_lock:
            found = self._coupler_device(hardware2program_ref_id)
        return found is not None and found.is_coupler

    def _coupler_medium(self, segment_id: int) -> str | None:
        """The medium of the segment when it is where a line (or area) is coupled to the one
        above: a line's main segment, not the backbone's; None for any other segment."""
        found, medium = (
            self._line_of_segment(segment_id),
            self.segment_medium(segment_id),
        )
        if found is None or medium is None or not medium[1]:
            return None
        area_number, line = found
        return None if area_number == line.line_number == 0 else medium[0]

    def _placed_as_coupler(
        self, hardware2program_ref_id: str | None, segment_id: int
    ) -> bool:
        """Whether a device on the segment can couple its line (or area) to the one above (see
        :func:`couples_line`); not for a device the catalog lacks."""
        medium = self._coupler_medium(segment_id)
        if medium is None:
            return False
        device = self._coupler_device(hardware2program_ref_id)
        return device is not None and couples_line(device, medium, main=True)

    def _needs_filter_table(self, app: Any) -> bool | None:
        """Whether a full download of the application ``app`` needs a filter table; None when its
        product data cannot be read. Loads the application."""
        from xknxeditor.download.filter_table import needs_filter_table

        if app is None:
            return False
        try:
            return needs_filter_table(app)
        except Exception as error:
            self._log.debug("application not readable", app=app.id, error=str(error))
            return None

    def _repeats_line(
        self, hardware2program_ref_id: str | None, segment_id: int
    ) -> bool | None:
        """Whether a coupler on a line's main segment is a repeater there: it has the line's
        medium on both sides, and the line above has another one. None when the line above has
        that medium too: it can be either then."""
        device = self._coupler_device(hardware2program_ref_id)
        found, medium = (
            self._line_of_segment(segment_id),
            self.segment_medium(segment_id),
        )
        if (
            device is None
            or found is None
            or medium is None
            or not has_medium_on_both_sides(device, medium[0])
        ):
            return False
        area_number, line = found
        above = 0 if line.line_number == 0 else area_number
        same_above = any(
            upper.medium_type == medium[0]
            for area in self.get_areas()
            if area.area_number == above
            for upper in self.get_lines(area.id)
            if upper.line_number == 0
        )
        return None if same_above else True

    def _starts_at_zero(
        self, hardware2program_ref_id: str | None, segment_id: int
    ) -> bool:
        """Whether a device gets the number 0 on the segment while that is free: its hardware is
        a coupler and the segment is a line's main one. Everything else starts at 1."""
        if not hardware2program_ref_id:
            return False
        medium = self.segment_medium(segment_id)
        roles = self._catalog.program_roles([hardware2program_ref_id])
        is_coupler, _mask = roles.get(hardware2program_ref_id, (False, ""))
        return is_coupler and medium is not None and medium[1]

    def _copy_starts_at_zero(self, source: "DeviceRow", segment_id: int) -> bool:
        """Whether a copy of ``source`` gets the number 0 on the segment (see
        :meth:`_starts_at_zero`). When the catalog lacks its hardware program, a source at 0
        with the application of a coupler is one."""
        program = source.hardware2program_ref_id
        if program and self._catalog.program_roles([program]):
            return self._starts_at_zero(program, segment_id)
        medium = self.segment_medium(segment_id)
        if source.address != 0 or medium is None or not medium[1]:
            return False
        app = self._resolve_app(program, source.application_program_ref_id)
        facts = app.available_facts() if app is not None else None
        return facts is not None and facts.mask_version in COUPLER_MASKS

    def takes_coupler_address(
        self, device: Device, area_number: int, line_number: int
    ) -> bool:
        """Whether ``device`` gets the number 0 when its address moves it to the line
        ``area_number.line_number``: 0 is free there and it starts at it."""
        line = next(
            (
                line
                for area in self.get_areas()
                if area.area_number == area_number
                for line in self.get_lines(area.id)
                if line.line_number == line_number
            ),
            None,
        )
        if self._pid is None or line is None or line.main_segment_id is None:
            return False
        # A device on the line already stays in its segment.
        segment_id = self.device_segments().get(device.node_id)
        if segment_id not in {segment.id for segment in line.segments}:
            segment_id = line.main_segment_id
        program = self._svc.device_programs(self._pid).get(device.node_id)
        return 0 not in self._svc.line_numbers_in_use(
            self._pid, line.id
        ) and self._starts_at_zero(program, segment_id)

    def _coupler_of(
        self, node_id: int, hardware2program_ref_id: str | None
    ) -> tuple[CouplerDevice, str] | None:
        """A device's coupler data and name for the coupler rules (see ``CouplerOf``)."""
        device = self._coupler_device(hardware2program_ref_id)
        if device is None:
            return None
        return device, self._label_of(node_id, str(node_id))

    def _label_of(self, node_id: int, otherwise: str) -> str:
        """A device as the lists show it, or ``otherwise`` when it could not be built. After an
        edit this builds all devices again, so ask only when the name is shown."""
        device = self.find_device_by_node_id(node_id)
        return device_label(device) if device is not None else otherwise

    def move_line(self, line_id: int, area_id: int) -> str | None:
        """Put a sub line into another area ("Move to"), one undo step: it keeps its number when
        that is free there, else gets the lowest free one; its devices keep their device
        numbers. The reason it cannot be, or None."""
        if self._topology_blocked("line", line_id, changes_addresses=True):
            return
        if self._pid is None:
            return None
        _couplers, ip_routers = self._device_roles()
        try:
            step = functools.partial(
                self._svc.move_line,
                self._pid,
                line_id,
                area_id,
                coupler_of=self._coupler_of,
                ip_routers=ip_routers,
                line_names=self._line_names(),
                couplers=self._line_couplers(),
            )
            if self._step_blocked(step) or self._place_full(step):
                return None
            step()
        except MediumError as error:
            return medium_error_text(error)
        except KeyError as error:
            return str(error.args[0])
        self._bump()
        return None

    def move_segment(self, segment_id: int, line_id: int) -> str | None:
        """Put a sub-segment onto another line ("Move to"), one undo step: it gets the line's
        lowest free segment number, its devices keep their numbers unless one is taken there.
        The reason it cannot be, or None."""
        if self._topology_blocked("segment", segment_id, changes_addresses=True):
            return
        if self._pid is None:
            return None
        _couplers, ip_routers = self._device_roles()
        try:
            step = functools.partial(
                self._svc.move_segment,
                self._pid,
                segment_id,
                line_id,
                coupler_of=self._coupler_of,
                ip_routers=ip_routers,
                line_names=self._line_names(),
                couplers=self._line_couplers(),
            )
            if self._step_blocked(step) or self._place_full(step):
                return None
            step()
        except MediumError as error:
            return medium_error_text(error)
        except AdditionalAddressError as error:
            return additional_address_error_text(error)
        except KeyError as error:
            return str(error.args[0])
        self._bump()
        return None

    def check_device_medium(
        self,
        hardware2program_ref_id: str | None,
        segment_id: int,
        label: str | Callable[[], str],
        *,
        moving: Collection[int] = (),
        check_couplers: bool = True,
    ) -> None:
        """Raise a ``MediumError`` naming the device ``label`` when it may not go to the segment:
        a coupler or KNXnet/IP router by the rules of ``coupler_rules`` (unless not
        ``check_couplers``; ``moving`` are the devices being moved there), any other device when
        its hardware does not support the segment's medium. A device whose hardware the catalog
        lacks or lists without media is not checked. A ``label`` that takes long to make is given
        as a function, which is not called for a device whose medium suits."""
        if not hardware2program_ref_id:
            return
        target = self.segment_medium(segment_id)
        if target is None:
            return
        medium, main = target
        rules = self.placement_rules(hardware2program_ref_id)
        device = rules.coupler if check_couplers else None
        if device is not None and self._pid is not None:
            _couplers, ip_routers = self._device_roles()
            self._svc.check_coupler(
                self._pid,
                segment_id,
                device,
                label() if callable(label) else label,
                ip_routers=ip_routers,
                moving=moving,
                line_names=self._line_names(),
            )
        if rules.fits(medium):
            return
        raise MediumError(
            "device_line_medium" if main else "device_segment_medium",
            device=label() if callable(label) else label,
        )

    def placement_rules(self, hardware2program_ref_id: str | None) -> PlacementRules:
        """What :meth:`check_device_medium` goes by for a device of the program, also to check
        it in a topology that is only planned."""
        return PlacementRules(
            frozenset(self._device_media(hardware2program_ref_id)),
            self._coupler_device(hardware2program_ref_id),
        )

    def _check_line_medium(self, node_id: int, address: str) -> None:
        """Raise a ``MediumError`` when the individual address ``address`` moves the device to
        another line, onto a main segment whose medium its hardware does not support."""
        try:
            area_number, line_number, _device = parse_ia(address)
            placement = self._svc.device_placement(cast(str, self._pid), node_id)
        except (KeyError, ValueError):
            return
        area = next((a for a in self.get_areas() if a.area_number == area_number), None)
        line = next(
            (
                ln
                for ln in (self.get_lines(area.id) if area is not None else [])
                if ln.line_number == line_number
            ),
            None,
        )
        if line is None or line.id == placement.line_id or line.main_segment_id is None:
            return
        self.check_device_medium(
            placement.hardware2program_ref_id,
            line.main_segment_id,
            functools.partial(self._label_of, node_id, address),
            check_couplers=False,
        )

    def unlink_device(self, node_id: int) -> None:
        """Take a device off its line ("Unlink"): it is on no line then, without an individual
        address. Undoable; nothing for a device on no line."""
        if self._pid is None or self._address_change_blocked(node_id):
            return
        step = functools.partial(
            self._svc.unlink_device,
            self._pid,
            node_id,
            couplers=self._line_couplers(),
        )
        if self._step_blocked(step):
            return
        with self.noticing_outgrown():
            step()
        self._bump()

    def park_device(self, node_id: int) -> None:
        """Clear a device's device number ("Park"): it stays on its line ("1.5.-"). Undoable;
        nothing for a device without one."""
        if self._pid is None or self._address_change_blocked(node_id):
            return
        step = functools.partial(
            self._svc.park_device, self._pid, node_id, couplers=self._line_couplers()
        )
        if self._step_blocked(step):
            return
        with self.noticing_outgrown():
            step()
        self._bump()

    @io_guarded(dict)
    @revision_cached
    def device_lines(self) -> dict[int, str]:
        """The line of every device on one, as its individual address starts: ``node id ->
        "1.5"``; a device without a device number shows as "1.5.-"."""
        place: dict[int, str] = {}
        for area in self.get_areas():
            for line in self.get_lines(area.id):
                text = f"{area.area_number}.{line.line_number}"
                for segment_id in (
                    line.main_segment_id,
                    *(s.id for s in line.segments),
                ):
                    if segment_id is not None:
                        place[segment_id] = text
        return {
            node_id: place[segment_id]
            for node_id, segment_id in self.device_segments().items()
            if segment_id in place
        }

    def parked_address(self, node_id: int) -> str:
        """Its line's address with "-" ("1.5.-") for a device on a line, "" on no line: what
        shows for it while it has no device number."""
        line = self.device_lines().get(node_id)
        return f"{line}.-" if line is not None else ""

    def move_device_to_segment(self, node_id: int, segment_id: int) -> None:
        """Move a device to a segment: within its line it keeps its address, into another line
        it gets that line's lowest free one. A coupler moved to a line's main segment, also
        within its line, gets x.y.0 when that is free. Undoable. Raises ``MediumError`` when the
        device's hardware does not support the segment's medium, ``ValueError`` when the line is
        full."""
        if self._pid is None or self._address_change_blocked(node_id):
            return
        placement = self._svc.device_placement(self._pid, node_id)
        if placement.segment_id == segment_id:
            return
        self.check_device_medium(
            placement.hardware2program_ref_id,
            segment_id,
            functools.partial(self._label_of, node_id, str(node_id)),
            moving={node_id},
        )
        target_line = next(
            (
                line
                for lines in (self._lines_cache or {}).values()
                for line in lines
                if line.main_segment_id == segment_id
                or any(s.id == segment_id for s in line.segments)
            ),
            None,
        )
        if target_line is None:
            raise SegmentGone(f"no segment with id {segment_id}")
        coupler = self._starts_at_zero(placement.hardware2program_ref_id, segment_id)
        if target_line.id != placement.line_id:
            address = self._svc.next_free_individual_address(
                self._pid, target_line.id, coupler=coupler
            )
        elif (
            coupler
            and placement.address is not None
            and 0 not in self._svc.line_numbers_in_use(self._pid, target_line.id)
        ):
            address = 0
        else:
            address = placement.address
        step = functools.partial(
            self._svc.move_device,
            self._pid,
            node_id,
            segment_id,
            address,
            couplers=self._line_couplers(),
        )
        if self._step_blocked(step) or self._place_full(step):
            return
        step()
        self._bump()
