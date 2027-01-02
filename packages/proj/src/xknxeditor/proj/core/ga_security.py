"""The effective KNX Data Secure state of group addresses and devices.

A device is commissioned securely ("Secure Commissioning" activated) when the project holds a Tool
Key for it (``<Security @ToolKey>``). A group address with Security ``On`` is secured and one with
``Off`` is not. In the default ``Auto`` mode it is decided per security domain
(:mod:`.security_domains`): secured where every device linked to it is commissioned securely (a
device commissioned in the clear could not take part in its secured communication), in the clear
where one is not; a coupler used as Security Proxy translates between the two. When the project has
the coupler of every line and none is used as Security Proxy, it is one domain: a group address is
secured when it is linked and every device linked to it is commissioned securely. The state is
derived from the links whenever it is needed
(:func:`project_security`), so a change of a link or of a device's secure commissioning counts
everywhere at once.

A main or middle group with Security ``On`` or ``Off`` forces it on every group address and group
below it: the nearest such group above an address decides, the address's own mode only counts
while none does. The own modes stay stored, so they count again once the group is back on ``Auto``.
"""

from __future__ import annotations

import itertools
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Callable, Collection, Hashable, Iterable, Iterator, Mapping
from typing import Any

from sqlalchemy import String, cast, event, func, or_
from sqlalchemy.orm import Session

from ..models import (
    Area,
    ComObject,
    ComObjectLink,
    Device,
    GroupAddress,
    GroupRange,
    Line,
    Segment,
)
from . import ip_secure
from .medium import MEDIUM_IP, MEDIUM_RF
from .security_domains import (
    PLAIN,
    SECURE,
    Domains,
    GroupSecurity,
    InterfaceLink,
    ObjectLink,
    SecurityContradiction,
    SegmentInfo,
)

#: The ``@Security`` values of a group address that let its links decide (``None`` = default).
AUTO_MODES: frozenset[str | None] = frozenset({None, "Auto"})
#: The ``@Security`` values of a group that force it on everything below it.
FORCED_MODES: frozenset[str | None] = frozenset({"On", "Off"})


def forcing_range(group_range: GroupRange | None) -> GroupRange | None:
    """The nearest group from ``group_range`` up (itself included) that forces its Security;
    None when none does."""
    while group_range is not None:
        if group_range.security_mode in FORCED_MODES:
            return group_range
        group_range = group_range.parent
    return None


def effective_mode(group_address: GroupAddress) -> str | None:
    """The Security mode that counts for a group address: the one of the nearest group above it
    that forces one, else its own."""
    forcing = forcing_range(group_address.group_range)
    return forcing.security_mode if forcing is not None else group_address.security_mode


def modes_changed_by_move(
    moving: GroupAddress | GroupRange, place: GroupRange | None
) -> dict[int, str | None]:
    """The Security modes that would count (see :func:`effective_mode`) once a group address, or a
    group with all below it, is in the group ``place`` (None: at the top), by group address id:
    only those that are others than now."""
    above = moving.group_range if isinstance(moving, GroupAddress) else moving.parent
    now, then = forcing_range(above), forcing_range(place)
    old = None if now is None else now.security_mode
    new = None if then is None else then.security_mode
    if old == new:
        return {}
    found = [moving] if isinstance(moving, GroupAddress) else []
    groups = [] if isinstance(moving, GroupAddress) else [moving]
    while groups:
        group = groups.pop()
        # One that forces its own Security does so anywhere.
        if group.security_mode not in FORCED_MODES:
            found.extend(group.group_addresses)
            groups.extend(group.children)
    return {
        ga.id: new or ga.security_mode
        for ga in found
        if (new or ga.security_mode) != (old or ga.security_mode)
    }


# SQLite takes a limited number of values in a statement.
_IN_ONE_STATEMENT = 10_000


def portions(ids: Collection[int]) -> Iterator[tuple[int, ...]]:
    """The ids in portions that fit into a statement."""
    return itertools.batched(ids, _IN_ONE_STATEMENT, strict=False)


def effective_modes(
    session: Session, group_address_ids: Collection[int] | None = None
) -> dict[int, str | None]:
    """The Security mode that counts for every group address, or for those with the ids (see
    :func:`effective_mode`)."""
    ranges = {
        range_id: (parent_id, mode)
        for range_id, parent_id, mode in session.query(
            GroupRange.id, GroupRange.parent_id, GroupRange.security_mode
        )
    }
    forced: dict[int, str | None] = {}

    def forced_by(range_id: int | None) -> str | None:
        if range_id is None or range_id not in ranges:
            return None
        if range_id not in forced:
            parent_id, mode = ranges[range_id]
            forced[range_id] = mode if mode in FORCED_MODES else forced_by(parent_id)
        return forced[range_id]

    rows = session.query(
        GroupAddress.id, GroupAddress.group_range_id, GroupAddress.security_mode
    )
    found = (
        [rows]
        if group_address_ids is None
        else [rows.filter(GroupAddress.id.in_(p)) for p in portions(group_address_ids)]
    )
    return {
        ga_id: forced_by(range_id) or mode
        for ga_id, range_id, mode in itertools.chain.from_iterable(found)
    }


def security_attributes(device: Device) -> dict[str, str]:
    """The attributes of the device's stored ``<Security>`` (empty when it has none)."""
    raw = (device.extra_subtrees or {}).get("Security")
    if not raw:
        return {}
    try:
        return dict(ET.fromstring(raw).attrib)
    except ET.ParseError:
        return {}


def secure_commissioned(device: Device) -> bool:
    """Whether the device is commissioned securely: the project holds a Tool Key for it."""
    return bool(security_attributes(device).get("ToolKey"))


def is_secured(
    mode: str | None, devices: Iterable[int], commissioned: set[int]
) -> bool:
    """Whether a group address with Security ``mode``, linked to ``devices``, is secured, given
    the securely commissioned devices."""
    if mode == "On":
        return True
    if mode not in AUTO_MODES:
        return False
    linked = set(devices)
    return bool(linked) and linked <= commissioned


def commissioned_devices(session: Session) -> set[int]:
    """The ids of the devices commissioned securely."""
    return {
        device_id
        for device_id, subtrees in session.query(Device.id, Device.extra_subtrees)
        if subtrees and _has_tool_key(subtrees.get("Security"))
    }


def commissioned_device_on(session: Session, group_address_id: int) -> bool:
    """Whether a device with a group object linked to the group address is commissioned
    securely. One query, as every new link asks it for all devices on its group address."""
    stored = (
        session.query(Device.extra_subtrees)
        .join(ComObject, ComObject.device_id == Device.id)
        .join(ComObjectLink, ComObjectLink.com_object_id == ComObject.id)
        .filter(ComObjectLink.group_address_id == group_address_id)
    )
    return any(
        subtrees and _has_tool_key(subtrees.get("Security")) for (subtrees,) in stored
    )


def loaded_key_devices(session: Session) -> set[int]:
    """The ids of the devices that hold a Tool Key of the project (``@LoadedToolKey``)."""
    return {
        device_id
        for device_id, subtrees in session.query(Device.id, Device.extra_subtrees)
        if subtrees and _has_key(subtrees.get("Security"), "LoadedToolKey")
    }


def linked_devices(session: Session) -> dict[int, set[int]]:
    """Each linked group address's id -> the ids of the devices linked to it."""
    linked: dict[int, set[int]] = defaultdict(set)
    rows = session.query(ComObjectLink.group_address_id, ComObject.device_id).join(
        ComObject, ComObject.id == ComObjectLink.com_object_id
    )
    for group_address_id, device_id in rows:
        linked[group_address_id].add(device_id)
    return linked


def secured_group_addresses(session: Session) -> set[int]:
    """The ids of the group addresses that are secured now, in at least one security domain
    (see :func:`project_security`)."""
    security = project_security(session, for_tables=True)
    return security.secured_anywhere | security.always_secured(session)


def _always_secured(session: Session) -> set[int]:
    if (
        session.query(GroupRange.id)
        .filter(GroupRange.security_mode.in_(FORCED_MODES))
        .first()
        is not None
    ):
        return {ga for ga, mode in effective_modes(session).items() if mode == "On"}
    rows = session.query(GroupAddress.id).filter(GroupAddress.security_mode == "On")
    return {ga_id for (ga_id,) in rows}


# -- per security domain ------------------------------------------------------------------------

#: ``session.info`` key of what the project data alone cannot tell (see :class:`SecurityContext`).
CONTEXT_KEY = "security_context"
_CACHE_KEY = "_project_security"
_LISTENS_KEY = "_project_security_listens"


class SecurityContext:
    """What deciding the security domains needs from the products, for a project's session
    (``session.info[CONTEXT_KEY]``). The defaults know no product: no device is a coupler, every
    bus interface is on the device's own address."""

    def coupler(self, device: Device) -> tuple[bool, bool]:
        """Whether the device is a coupler, and whether it is one with the security extensions
        that can be used as a Security Proxy."""
        return False, False

    def product(self, device: Device) -> Hashable:
        """What stands for the device's product: of two devices with the same, only one is asked
        about by :meth:`coupler`, :meth:`interface_index` and :meth:`is_tunnel`."""
        return device.id

    def interface_index(self, device: Device, ref_id: str) -> int:
        """The address index of the device's bus interface (0: the device's own address)."""
        return 0

    def is_tunnel(self, device: Device, ref_id: str) -> bool:
        """Whether the device's bus interface is a tunnel of a KNX IP Secure device, which a
        tool sends through with the interface's own address."""
        return False

    def interface_secure(self, device: Device, ref_id: str, stored: bool) -> bool:
        """Whether the device's bus interface is secured, ``stored`` being its
        ``@IsSecureEnabled``: an internal one of the application is secured when the
        application supports security, any other as stored."""
        return stored

    def can_send(self, com_object: ComObject) -> bool:
        """Whether the flags of the group object, as stored now, let it send: it communicates,
        and transmits, answers read requests or requests a read. The project only knows the
        flags it changes, the others are the application's."""
        return True


def _by_source(session: Session, ends: Collection[str]) -> dict[str, int]:
    """The ids of the group addresses whose ``source_id`` ends with one of ``ends`` after its last
    ``_`` (what a ``@GroupAddressRefId`` names them by), by that end."""
    rows = session.query(GroupAddress.id, GroupAddress.source_id)
    # SQLite's substr has no last 0 characters: an empty end is looked for in all ids.
    if "" not in ends and len(ends) <= _IN_ONE_STATEMENT:
        by_length: dict[int, list[str]] = defaultdict(list)
        for end in ends:
            by_length[len(end)].append(end)
        rows = rows.filter(
            or_(
                False,
                *(
                    func.substr(GroupAddress.source_id, -length).in_(same)
                    for length, same in by_length.items()
                ),
            )
        )
    return {
        end: ga_id
        for ga_id, source in rows
        if source and (end := source.rsplit("_", 1)[-1]) in ends
    }


class ProjectSecurity:
    """The security domains of a project and where its group addresses are secured in them.

    ``for_tables``: only of the group addresses a security table can hold, which is much faster.
    Those are the ones linked to a device commissioned securely or assigned to a bus interface.
    Any other is in the clear everywhere or, with Security ``On``, secured on both sides of every
    Security Proxy, and decides nothing about these: only the links of securely commissioned
    devices connect group addresses. The others are not known here then, as if not there.

    ``modes``: the Security modes that count for these group addresses (by id) instead of the
    project's, to tell what a change of them would do."""

    def __init__(
        self,
        session: Session,
        *,
        for_tables: bool = False,
        modes: Mapping[int, str | None] | None = None,
    ) -> None:
        self.for_tables = for_tables
        context = session.info.get(CONTEXT_KEY)
        self.context = (
            context if isinstance(context, SecurityContext) else SecurityContext()
        )
        self.commissioned = commissioned_devices(session)
        devices = session.query(Device).all()
        self.devices = {d.id: d for d in devices}
        self.segments = {s.id: s for s in self._segments(session, devices)}
        self.domains = Domains(self.segments.values())
        self._objects: dict[int, list[ObjectLink]] = defaultdict(list)
        self._linked: dict[int, set[int]] = defaultdict(set)
        # Every link: (com object id, device id, group address id, sending).
        self.links: list[tuple[int, int, int, bool]] = [
            (com_object_id, device_id, ga_id, sending)
            for com_object_id, device_id, ga_id, sending in session.query(
                ComObjectLink.com_object_id,
                ComObject.device_id,
                ComObjectLink.group_address_id,
                ComObjectLink.is_sending,
            ).join(ComObject, ComObject.id == ComObjectLink.com_object_id)
        ]
        # The addresses (raw) of the tunnels among those interfaces, each with its device (id).
        self.tunnels: dict[int, list[tuple[int, int]]] = defaultdict(list)
        self.interfaces = self._interface_links(session, devices)
        if for_tables:
            used = {
                ga_id
                for _com_object_id, device_id, ga_id, _sending in self.links
                if device_id in self.commissioned
            }
            used |= self.interfaces.keys()
            self.links = [link for link in self.links if link[2] in used]
            self.modes = effective_modes(session, used)
        else:
            self.modes = effective_modes(session)
        if modes is not None:
            self.modes.update(modes)
        by_object: dict[int, list[int]] = defaultdict(list)
        # The sending ones by group address: (com object id, device id).
        self._sending: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for com_object_id, device_id, ga_id, sending in self.links:
            by_object[com_object_id].append(ga_id)
            if sending:
                self._sending[ga_id].append((com_object_id, device_id))
        for com_object_id, device_id, ga_id, _sending in self.links:
            self._linked[ga_id].add(device_id)
            device = self.devices.get(device_id)
            if device is None or device.address is None or device.segment_id is None:
                continue
            self._objects[ga_id].append(
                ObjectLink(
                    segment=device.segment_id,
                    secure_device=device_id in self.commissioned,
                    others=tuple(g for g in by_object[com_object_id] if g != ga_id),
                )
            )
        # The lookups hold the dicts, not self: every edit replaces this evaluation, and without
        # a reference cycle it is freed at once.
        objects, interfaces = self._objects, self.interfaces
        self.security = GroupSecurity(
            self.domains,
            self.modes.get,
            lambda ga: objects.get(ga, []),
            lambda ga: [link for link, _device in interfaces.get(ga, [])],
        )
        self._fallback: dict[int, bool] = {}
        self._always: set[int] | None = None
        self.secured_anywhere = {
            ga_id for ga_id in self.modes if self._secured_anywhere(ga_id)
        }

    def always_secured(self, session: Session) -> set[int]:
        """The ids of the group addresses secured in every security domain, whatever they are
        linked to: those whose Security that counts is ``On`` (see :func:`effective_mode`), also
        those that ``for_tables`` leaves out. Read once, not to be changed."""
        if self._always is None:
            self._always = _always_secured(session)
        return self._always

    def _segments(self, session: Session, devices: list[Device]) -> list[SegmentInfo]:
        on_segment: dict[int, list[Device]] = defaultdict(list)
        for device in sorted(devices, key=lambda d: d.id):
            if device.segment_id is not None:
                on_segment[device.segment_id].append(device)
        # Asked once per product: the catalog is slow compared with all else here.
        known: dict[Hashable, tuple[bool, bool]] = {}

        def coupler_of(device: Device) -> tuple[bool, bool]:
            product = self.context.product(device)
            if product not in known:
                known[product] = self.context.coupler(device)
            return known[product]

        infos: list[SegmentInfo] = []
        rows = (
            session.query(Segment, Line.address, Area.address)
            .join(Line, Line.id == Segment.line_id)
            .join(Area, Area.id == Line.area_id)
            .all()
        )
        for segment, line, area in rows:
            ip = segment.medium_type == MEDIUM_IP
            members = on_segment.get(segment.id, [])
            if segment.number == 0:
                # The device numbered 0 feeds a line's main segment, whatever it is.
                feeding = next((d for d in members if d.address == 0), None)
                coupler = (
                    feeding if feeding is not None and coupler_of(feeding)[0] else None
                )
            else:
                feeding = next(
                    (d for d in members if d.address is not None and coupler_of(d)[0]),
                    None,
                )
                coupler = feeding
            if feeding is None:
                proxied = not ip
            else:
                proxied = feeding.id in self.commissioned and all(coupler_of(feeding))
            infos.append(
                SegmentInfo(
                    id=segment.id,
                    area=area,
                    line=line,
                    number=segment.number,
                    ip=ip,
                    proxied=proxied,
                    coupler=coupler.id if coupler is not None else None,
                    rf=segment.medium_type == MEDIUM_RF,
                    domain_address=segment.domain_address,
                )
            )
        return infos

    def _interface_links(
        self, session: Session, devices: list[Device]
    ) -> dict[int, list[tuple[InterfaceLink, Device]]]:
        """The bus interfaces in use each group address is assigned to: those of addressed
        devices, on the device's own address or on an additional address that is set. The
        tunnels among them are noted in ``tunnels`` too."""
        links: dict[int, list[tuple[InterfaceLink, Device]]] = defaultdict(list)
        assigned: list[tuple[Device, ET.Element]] = []
        for device in devices:
            raw = (device.extra_subtrees or {}).get("BusInterfaces")
            if not raw or device.address is None or device.segment_id is None:
                continue
            if "GroupAddressRefId" in raw:
                assigned.append((device, ip_secure.bus_interfaces(raw)))
        if not assigned:
            return links
        by_source = _by_source(
            session,
            {
                ref.rsplit("_", 1)[-1]
                for _device, root in assigned
                for connector in root.iter("Connector")
                if (ref := connector.get("GroupAddressRefId"))
            },
        )
        # Asked once per product and bus interface, as in _segments.
        indexes: dict[Hashable, int] = {}
        tunnels: dict[Hashable, bool] = {}
        for device, root in assigned:
            product = self.context.product(device)
            addressed = {
                index: extra.address
                for index, extra in enumerate(device.additional_addresses, start=1)
                if extra.address is not None
            }
            segment = self.segments.get(device.segment_id or -1)
            for element in root.iter("BusInterface"):
                if element.find(".//Connector") is None:
                    continue
                ref_id = element.get("RefId", "")
                key = product, ref_id
                if key not in indexes:
                    indexes[key] = self.context.interface_index(device, ref_id)
                index = indexes[key]
                if index != 0 and index not in addressed:
                    continue
                secure = self.context.interface_secure(
                    device, ref_id, ip_secure.stored_secure(element)
                )
                tunnel = None
                if index != 0 and segment is not None:
                    if key not in tunnels:
                        tunnels[key] = self.context.is_tunnel(device, ref_id)
                    if tunnels[key]:
                        line = (segment.area << 12) | (segment.line << 8)
                        tunnel = line | addressed[index]
                for connector in element.iter("Connector"):
                    ref = connector.get("GroupAddressRefId")
                    ga_id = by_source.get(ref.rsplit("_", 1)[-1]) if ref else None
                    if ga_id is None:
                        continue
                    links[ga_id].append(
                        (InterfaceLink(device.segment_id, secure), device)
                    )
                    if tunnel is not None:
                        self.tunnels[ga_id].append((tunnel, device.id))
        return links

    def _has_links(self, ga_id: int) -> bool:
        """Whether the group address has a link that can count in a domain; without one it takes
        part in none in ``Auto`` mode."""
        return ga_id in self._objects or ga_id in self.interfaces

    def _secured_anywhere(self, ga_id: int) -> bool:
        mode = self.modes.get(ga_id)
        if mode == "On":
            return True
        if mode not in AUTO_MODES or not self._has_links(ga_id):
            return False
        try:
            return SECURE in self.security.states(ga_id).values()
        except SecurityContradiction:
            return self._contradicted(ga_id)

    def state(self, ga_id: int) -> str:
        """The security state of the group address over all domains: ``"secure"`` (secured in
        every domain it takes part in), ``"plain"`` (in the clear in all of them), ``"mixed"``
        (secured in some, in the clear in others) or ``"none"`` (``Auto`` and taking part in no
        domain)."""
        mode = self.modes.get(ga_id)
        if mode == "On":
            return "secure"
        if mode not in AUTO_MODES:
            return "plain"
        if not self._has_links(ga_id):
            return "none"
        try:
            states = set(self.security.states(ga_id).values())
        except SecurityContradiction:
            return "secure" if self._contradicted(ga_id) else "plain"
        if not states:
            return "none"
        if SECURE not in states:
            return "plain"
        return "mixed" if PLAIN in states else "secure"

    def local_domain(
        self, local_address: int, rf_domain_address: int | None = None
    ) -> int | None:
        """The domain of a connection with the individual address ``local_address`` (raw): of
        the main segment of its line, or, through an RF interface with ``rf_domain_address``,
        of the RF segment with that domain address (its line's first, else any); None when the
        project lacks it."""
        area, line = local_address >> 12, (local_address >> 8) & 0x0F
        segments = sorted(self.segments.values(), key=lambda s: (s.number, s.id))
        if rf_domain_address is not None:
            on_rf = [
                s for s in segments if s.rf and s.domain_address == rf_domain_address
            ]
            found = next(
                (s for s in on_rf if (s.area, s.line) == (area, line)),
                on_rf[0] if on_rf else None,
            )
        else:
            found = next(
                (
                    s
                    for s in segments
                    if (s.area, s.line) == (area, line) and s.number == 0
                ),
                None,
            )
        return None if found is None else self.domains.of_segment.get(found.id)

    def sent_secured(self, ga_id: int, local_domain: int | None) -> bool:
        """Whether a connection in ``local_domain`` sends on the group address secured: when it
        is secured in every domain it takes part in, or, secured in some only, when it is
        secured in ``local_domain`` (in the clear when that is unknown or it takes no part
        there)."""
        state = self.state(ga_id)
        if state == "secure":
            return True
        if state != "mixed" or local_domain is None:
            return False
        try:
            return self.security.secured(ga_id, local_domain) is True
        except SecurityContradiction:
            return False

    def _contradicted(self, ga_id: int) -> bool:
        """Links that contradict each other: the group address is decided as if the project
        had a single domain."""
        if ga_id not in self._fallback:
            self._fallback[ga_id] = is_secured(
                self.modes.get(ga_id), self._linked.get(ga_id, ()), self.commissioned
            )
        return self._fallback[ga_id]

    def domain_of(self, device_id: int) -> int | None:
        """The security domain of a device (None for one on no segment)."""
        device = self.devices.get(device_id)
        if device is None or device.segment_id is None:
            return None
        return self.domains.of_segment.get(device.segment_id)

    def secured_in(self, ga_id: int, domain: int | None) -> bool:
        """Whether the group address is secured in the domain."""
        mode = self.modes.get(ga_id)
        if mode == "On":
            return True
        if mode not in AUTO_MODES or domain is None:
            return False
        try:
            return self.security.secured(ga_id, domain) is True
        except SecurityContradiction:
            return self._contradicted(ga_id)

    def secured_for(self, device_id: int, ga_id: int) -> bool:
        """Whether the group address is secured in the device's domain."""
        return self.secured_in(ga_id, self.domain_of(device_id))

    def sides(self, device_id: int) -> tuple[int, int] | None:
        """The domains on the primary and on the secondary side of a coupler used as Security
        Proxy: the domain above the one it feeds, and that one; None when it feeds none."""
        secondary = self.domain_of(device_id)
        if secondary is None or self.domains.domains[secondary].proxy != device_id:
            return None
        primary = self.domains.domains[secondary].parent
        return None if primary is None else (primary, secondary)

    def senders(
        self,
        ga_id: int,
        domain: int,
        can_send: Callable[[int], bool] | None = None,
        do_not_join: int | None = None,
    ) -> tuple[set[int], set[int], list[int]]:
        """Who may send on a group address secured in the domain: the devices (ids) with a
        group object sending on it that may send and are commissioned securely, the devices
        whose secured bus interfaces it is assigned to, both within the domains it reaches
        without being translated (not through ``do_not_join``), and the Security Proxies that
        translate it into them."""
        try:
            reached, proxies = self.security.extent(ga_id, domain, do_not_join)
        except SecurityContradiction:
            reached, proxies = set(range(len(self.domains.domains))), []
        segments = {
            segment for d in reached for segment in self.domains.domains[d].segments
        }
        devices: set[int] = set()
        for com_object_id, device_id in self._sending.get(ga_id, ()):
            if device_id not in self.commissioned:
                continue
            device = self.devices.get(device_id)
            if device is None or device.address is None:
                continue
            if device.segment_id not in segments:
                continue
            if can_send is None or can_send(com_object_id):
                devices.add(device_id)
        interfaces = {
            device.id
            for link, device in self.interfaces.get(ga_id, [])
            if link.secure
            and link.segment in segments
            and device.id in self.commissioned
        }
        return devices, interfaces, proxies


def project_security(session: Session, *, for_tables: bool = False) -> ProjectSecurity:
    """The project's security domains and group address security (see :class:`ProjectSecurity`),
    computed once until the session's next flush or rollback. ``for_tables``: one of only the
    group addresses a security table can hold is enough."""
    cached = session.info.get(_CACHE_KEY)
    if (
        isinstance(cached, ProjectSecurity)
        and (for_tables or not cached.for_tables)
        and not (session.new or session.dirty or session.deleted)
    ):
        return cached
    if not session.info.get(_LISTENS_KEY):
        session.info[_LISTENS_KEY] = True
        for name in ("after_flush", "after_rollback", "after_soft_rollback"):
            event.listen(session, name, _forget)
    result = ProjectSecurity(session, for_tables=for_tables)
    session.info[_CACHE_KEY] = result
    return result


def bus_interface_secured(
    session: Session, device: Device, ref_id: str, stored: bool | None = None
) -> bool:
    """Whether the device's bus interface is secured by its own setting, whatever the device's
    secure commissioning: what counts for the ``Auto`` group addresses assigned to it.
    ``stored`` takes the place of the stored setting."""
    if stored is None:
        root = ip_secure.bus_interfaces(
            (device.extra_subtrees or {}).get("BusInterfaces")
        )
        stored = ip_secure.stored_secure(ip_secure.bus_interface(root, ref_id))
    context = session.info.get(CONTEXT_KEY)
    if not isinstance(context, SecurityContext):
        return stored
    return context.interface_secure(device, ref_id, stored)


def takes_secured(session: Session, device: Device, ref_id: str) -> bool:
    """Whether a group address with Security ``On`` can be assigned to the device's bus
    interface: the interface is secured and the device commissioned securely."""
    return secure_commissioned(device) and bus_interface_secured(
        session, device, ref_id
    )


def unsecured_assignment(
    session: Session, group_address_ids: Collection[int]
) -> tuple[int, int] | None:
    """The first of the group addresses assigned to a bus interface that cannot take one with
    Security ``On`` (see :func:`takes_secured`), with the id of the interface's device."""
    if not group_address_ids:
        return None
    wanted: dict[str, int] | None = None
    for device in session.query(Device).filter(
        cast(Device.extra_subtrees, String).contains("GroupAddressRefId")
    ):
        root = ip_secure.bus_interfaces(
            (device.extra_subtrees or {}).get("BusInterfaces")
        )
        for element in root.iter("BusInterface"):
            ref_id = element.get("RefId", "")
            refs = ip_secure.connected_refs(root, ref_id)
            if not refs or takes_secured(session, device, ref_id):
                continue
            if wanted is None:
                wanted = {
                    source.rsplit("_", 1)[-1]: ga_id
                    for ga_id, source in session.query(
                        GroupAddress.id, GroupAddress.source_id
                    )
                    if source and ga_id in group_address_ids
                }
            for ref in refs:
                if (ga_id := wanted.get(ref.rsplit("_", 1)[-1])) is not None:
                    return ga_id, device.id
    return None


def assignments_lost(
    session: Session,
    device: Device,
    *,
    commissioned: bool,
    stored: bool | None = None,
    requires_security: Callable[[int], bool] | None = None,
) -> list[tuple[str, int]]:
    """The group addresses the device's bus interfaces cannot keep once the device is
    commissioned securely or not (``commissioned``) and the stored setting of all of them is
    ``stored`` (``None``: stays), as ``(@RefId, group address id)``: those with Security ``On``
    where the interface or the device is not secured, and on an interface that is not secured
    those with a group object that requires security (``requires_security(com object id)``)."""
    root = ip_secure.bus_interfaces((device.extra_subtrees or {}).get("BusInterfaces"))
    if root.find(".//Connector") is None:
        return []
    by_source = {
        source.rsplit("_", 1)[-1]: ga_id
        for ga_id, source in session.query(GroupAddress.id, GroupAddress.source_id)
        if source
    }
    modes = effective_modes(session)

    def required(ga_id: int) -> bool:
        return requires_security is not None and any(
            requires_security(com_object_id)
            for (com_object_id,) in session.query(
                ComObjectLink.com_object_id
            ).filter_by(group_address_id=ga_id)
        )

    lost: list[tuple[str, int]] = []
    for element in root.iter("BusInterface"):
        ref_id = element.get("RefId", "")
        secured = bus_interface_secured(session, device, ref_id, stored)
        for ref in ip_secure.connected_refs(root, ref_id):
            ga_id = by_source.get(ref.rsplit("_", 1)[-1])
            if ga_id is None:
                continue
            mode = modes.get(ga_id)
            if (mode == "On" and not (secured and commissioned)) or (
                mode in AUTO_MODES and not secured and required(ga_id)
            ):
                lost.append((ref_id, ga_id))
    return lost


def device_security_tables(session: Session) -> dict[int, frozenset[Any]]:
    """What the security tables of each securely commissioned device hold, to tell the devices a
    step changes them of: for each group address it is linked to that is secured for it, its id
    and who else may send on it (individual addresses, of an assigned bus interface also the
    additional ones), and for a coupler used as Security Proxy the same for each group address it
    may translate, with the side it is secured on. The partners of point-to-point links are not
    in it. Devices without a secured group address are left out."""
    if (
        session.query(Device.id)
        .filter(cast(Device.extra_subtrees, String).contains("ToolKey"))
        .first()
        is None
    ):
        return {}
    security = project_security(session, for_tables=True)
    if not security.secured_anywhere:
        return {}
    # The group objects :meth:`ProjectSecurity.senders` asks about.
    sending = {
        com_object_id
        for com_object_id, device_id, ga_id, sends in security.links
        if sends
        and device_id in security.commissioned
        and ga_id in security.secured_anywhere
    }
    objects = {
        com_object.id: com_object
        for ids in portions(sending)
        for com_object in session.query(ComObject).filter(ComObject.id.in_(ids))
    }
    sends_now: dict[int, bool] = {}

    def can_send(com_object_id: int) -> bool:
        if com_object_id not in sends_now:
            sends_now[com_object_id] = security.context.can_send(objects[com_object_id])
        return sends_now[com_object_id]

    def address(device_id: int) -> tuple[int | None, ...]:
        device = security.devices[device_id]
        segment = security.segments.get(device.segment_id or -1)
        if segment is None:
            return ()
        return (segment.area, segment.line, device.address)

    def senders(
        ga_id: int, domain: int, do_not_join: int | None = None
    ) -> set[tuple[int | None, tuple[Any, ...]]]:
        """Each sender's device id (None: its bus interface sends) and addresses."""
        devices, interfaces, proxies = security.senders(
            ga_id, domain, can_send, do_not_join
        )
        return {
            *((device_id, address(device_id)) for device_id in devices | set(proxies)),
            *(
                (
                    None,
                    (
                        *address(device_id),
                        *(
                            extra.address
                            for extra in security.devices[
                                device_id
                            ].additional_addresses
                        ),
                    ),
                )
                for device_id in interfaces
            ),
        }

    tables: dict[int, set[Any]] = defaultdict(set)
    known: dict[tuple[int, int], set[tuple[int | None, tuple[Any, ...]]]] = {}
    for _com_object_id, device_id, ga_id, _sending in security.links:
        if (
            device_id not in security.commissioned
            or ga_id not in security.secured_anywhere
        ):
            continue
        domain = security.domain_of(device_id)
        if domain is None or not security.secured_in(ga_id, domain):
            continue
        key = (ga_id, domain)
        if key not in known:
            known[key] = senders(ga_id, domain)
        others = frozenset(who for sender, who in known[key] if sender != device_id)
        tables[device_id].add((ga_id, others))
    proxies = {
        domain.proxy
        for domain in security.domains.domains
        if domain.proxy is not None and security.sides(domain.proxy) is not None
    }
    addresses = {
        ga_id: address
        for ids in portions(security.secured_anywhere if proxies else ())
        for ga_id, address in session.query(
            GroupAddress.id, GroupAddress.address
        ).filter(GroupAddress.id.in_(ids))
    }
    for proxy in proxies:
        sides = security.sides(proxy)
        if sides is None:
            continue
        for ga_id in security.secured_anywhere:
            secured = [side for side in sides if security.secured_in(ga_id, side)]
            if len(secured) != 1:
                continue
            (other,) = set(sides) - set(secured)
            others = frozenset(
                who
                for sender, who in senders(ga_id, secured[0], other)
                if sender != proxy
            )
            # Its address too: no link of the coupler tells of a new one.
            tables[proxy].add((addresses[ga_id], secured[0] == sides[0], others))
    return {device_id: frozenset(table) for device_id, table in tables.items()}


def group_address_security(session: Session, ga_id: int) -> dict[str, Any]:
    """Why a group address is secured or in the clear: its own and its effective Security mode
    (``"Auto"``, ``"On"``, ``"Off"``), the group forcing it (id or None), whether it is secured
    in at least one domain (``secured``), its state over all domains (``state``, see
    :meth:`ProjectSecurity.state`), whether its links contradict each other (``contradiction``: then
    decided as if the project had a single domain), the domains it takes part in
    (``domains``: index, the domain above, its segments as line and segment number, its
    Security Proxy, ``state`` "secured" or "plain"), and its links: the group objects
    (``group_objects``: com object id, device id and address, sending, whether the device is
    commissioned securely, domain) and the bus interfaces it is assigned to
    (``bus_interfaces``: device id and address, whether the interface is secured, domain).
    KeyError for an unknown id."""
    ga = session.get(GroupAddress, ga_id)
    if ga is None:
        raise KeyError(f"No group address with id {ga_id}")
    security = project_security(session)
    mode = security.modes.get(ga_id)
    forcing = forcing_range(ga.group_range)

    def address(device: Device) -> str | None:
        segment = security.segments.get(device.segment_id or -1)
        if segment is None or device.address is None:
            return None
        return f"{segment.area}.{segment.line}.{device.address}"

    group_objects: list[dict[str, Any]] = [
        {
            "com_object_id": com_object_id,
            "device_id": device_id,
            "device_address": address(device) if device is not None else None,
            "sending": sending,
            "device_secure": device_id in security.commissioned,
            "domain": security.domain_of(device_id),
        }
        for com_object_id, device_id, linked, sending in security.links
        if linked == ga_id
        for device in [security.devices.get(device_id)]
    ]
    bus_interfaces: list[dict[str, Any]] = [
        {
            "device_id": device.id,
            "device_address": address(device),
            "secure": link.secure,
            "domain": security.domains.of_segment.get(link.segment)
            if link.segment is not None
            else None,
        }
        for link, device in security.interfaces.get(ga_id, [])
    ]
    contradiction = False
    states: dict[int, bool] = {}
    if mode in AUTO_MODES:
        try:
            states = {
                domain: state == SECURE
                for domain, state in security.security.states(ga_id).items()
            }
        except SecurityContradiction:
            contradiction = True
    else:
        touched = [link["domain"] for link in [*group_objects, *bus_interfaces]]
        states = {domain: mode == "On" for domain in touched if domain is not None}
    domains: list[dict[str, Any]] = []
    for index in sorted(states):
        domain = security.domains.domains[index]
        proxy = security.devices.get(domain.proxy) if domain.proxy is not None else None
        domains.append(
            {
                "index": index,
                "above": domain.parent,
                "segments": [
                    {
                        "line": f"{security.segments[s].area}.{security.segments[s].line}",
                        "segment": security.segments[s].number,
                    }
                    for s in domain.segments
                ],
                "security_proxy": address(proxy) if proxy is not None else None,
                "state": "secured" if states[index] else "plain",
            }
        )
    return {
        "security": ga.security_mode or "Auto",
        "effective_security": mode or "Auto",
        "forced_by": forcing.id if forcing is not None else None,
        "secured": ga_id in security.secured_anywhere,
        "state": security.state(ga_id),
        "contradiction": contradiction,
        "domains": domains,
        "group_objects": group_objects,
        "bus_interfaces": bus_interfaces,
    }


def set_security_context(session: Session, context: SecurityContext | None) -> None:
    """Give the session what the products tell about couplers, group objects and bus
    interfaces (see :class:`SecurityContext`); None forgets it."""
    if context is None:
        session.info.pop(CONTEXT_KEY, None)
    else:
        session.info[CONTEXT_KEY] = context
    session.info.pop(_CACHE_KEY, None)


def _forget(session: Session, *_args: object) -> None:
    session.info.pop(_CACHE_KEY, None)


def exports_key(group_address: GroupAddress, secured: bool) -> bool:
    """Whether the group address's key is exported: while it is secured, or unlinked in ``Auto``
    mode. One that communicates in the clear because of its links or its mode is exported without
    a key; the project keeps it, so securing the address again brings back the same key."""
    if secured:
        return True
    return effective_mode(group_address) in AUTO_MODES and not group_address.links


def _has_tool_key(raw: str | None) -> bool:
    return _has_key(raw, "ToolKey")


def _has_key(raw: str | None, name: str) -> bool:
    """Whether the stored ``<Security>`` ``raw`` has the key attribute ``name``."""
    if not raw:
        return False
    try:
        return bool(ET.fromstring(raw).get(name))
    except ET.ParseError:
        return False
