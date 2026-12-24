"""Steps of the kinds that can change a KNX Data Secure table (see
:func:`.ga_security.device_security_tables`), but that do not as the project is now.

The tables hold what securely commissioned devices and Security Proxies need to know of the
secured group addresses. What they do not depend on:

- a group address with links of devices commissioned in the clear only, or with none: with Security
  ``Auto`` or ``Off`` it is secured nowhere, with ``On`` on both sides of every proxy, and no group
  object of a secure device passes its state on;
- the links of a securely commissioned device on no line, where a copy can be;
- a new device, which has no links, unless it feeds a segment;
- a line or segment without devices below which nothing is."""

from __future__ import annotations

from sqlalchemy import String, cast
from sqlalchemy.orm import Session

from ..models import (
    Area,
    ComObject,
    ComObjectLink,
    Device,
    GroupAddress,
    Line,
    Segment,
)
from .events import (
    COM_OBJECT_FLAGS,
    AddDevice,
    CreateLine,
    CreateSegment,
    Event,
    LinkComObject,
    RemoveGroupAddress,
    SetComObjectFlag,
    SetComObjectSending,
    SetFields,
    SetSegmentMedium,
    UnlinkComObject,
)
from .ga_security import secure_commissioned

# What ``SetFields`` sets that decides nothing about the tables. Any other field may.
_OTHER_KINDS = frozenset({"space", "trade", "function", "function_group_address"})
_OTHER_FIELDS = frozenset(
    {
        "acknowledges",
        "central",
        "comment",
        "completion_status",
        "datapoint_type",
        "datapoint_type_override",
        "description",
        "description_override",
        "extra_attributes",
        "function_text_override",
        "installation_hints",
        "is_global",
        "name",
        "priority",
        "text_override",
        *(f"{flag}_override" for flag in COM_OBJECT_FLAGS),
    }
)


def leaves_tables(session: Session, event: Event, *, undo: bool) -> bool:
    """Whether applying (or undoing) ``event`` now certainly leaves every security table as it
    is. Asked before the step. Events that each do also do together: none of them changes what
    the answer for another one depends on."""
    if isinstance(event, LinkComObject):
        return _in_no_table(session, event.com_object_id, event.group_address_id)
    if isinstance(event, SetComObjectFlag):
        com_object = session.get(ComObject, event.com_object_id)
        return com_object is not None and _never_a_sender(session, com_object)
    if isinstance(event, SetComObjectSending):
        link = session.get(ComObjectLink, event.link_id)
        return link is not None and not _takes_part(link.com_object.device)
    if isinstance(event, SetFields):
        return _other_fields(session, event, undo=undo)
    # Undone, the others would need what they made or removed.
    if undo:
        return False
    if isinstance(event, UnlinkComObject):
        link = session.get(ComObjectLink, event.target_id)
        return link is not None and _in_no_table(
            session, link.com_object_id, link.group_address_id
        )
    if isinstance(event, RemoveGroupAddress):
        return _only_plain(session, event.target_id)
    if isinstance(event, AddDevice):
        return _feeds_nothing(session, event)
    if isinstance(event, CreateLine):
        area = session.get(Area, event.area_id)
        return area is not None and _nothing_below(
            session, area.address, event.address, 0
        )
    if isinstance(event, CreateSegment):
        line = session.get(Line, event.line_id)
        return line is not None and _nothing_below(
            session, line.area.address, line.address, event.number
        )
    if isinstance(event, SetSegmentMedium):
        segment = session.get(Segment, event.segment_id)
        return (
            segment is not None
            and session.query(Device.id).filter_by(segment_id=segment.id).first()
            is None
            and _nothing_below(
                session,
                segment.line.area.address,
                segment.line.address,
                segment.number,
                segment.id,
            )
        )
    return False


def _takes_part(device: Device) -> bool:
    """Whether the device sends and receives secured: commissioned securely, with an address."""
    return (
        device.address is not None
        and device.segment_id is not None
        and secure_commissioned(device)
    )


def _in_no_table(session: Session, com_object_id: int, group_address_id: int) -> bool:
    """Whether a link between the two, there or not, is one no table depends on."""
    com_object = session.get(ComObject, com_object_id)
    if com_object is None:
        return False
    if secure_commissioned(com_object.device):
        # One on a line without an address yet has a table of its own.
        return com_object.device.segment_id is None
    return _only_plain(session, group_address_id)


def _only_plain(session: Session, group_address_id: int) -> bool:
    """Whether no securely commissioned device is linked to the group address and no bus
    interface is assigned to it."""
    group_address = session.get(GroupAddress, group_address_id)
    if group_address is None:
        return False
    subtrees = cast(Device.extra_subtrees, String)
    linked = (
        session.query(Device.id)
        .join(ComObject, ComObject.device_id == Device.id)
        .join(ComObjectLink, ComObjectLink.com_object_id == ComObject.id)
        .filter(ComObjectLink.group_address_id == group_address_id)
        .filter(subtrees.contains("ToolKey"))
    )
    if linked.first() is not None:
        return False
    if not group_address.source_id:
        return True
    # The end of its id is enough to look for: one too many is only compared.
    token = group_address.source_id.rsplit("_", 1)[-1]
    assigned = session.query(Device.id).filter(
        subtrees.contains("GroupAddressRefId"), subtrees.contains(token)
    )
    return assigned.first() is None


def _never_a_sender(session: Session, com_object: ComObject) -> bool:
    """Whether the group object's flags do not matter: only one of a device that takes part and
    has a sending link is in the tables of others."""
    if not _takes_part(com_object.device):
        return True
    sending = session.query(ComObjectLink.id).filter_by(
        com_object_id=com_object.id, is_sending=True
    )
    return sending.first() is None


def _other_fields(session: Session, event: SetFields, *, undo: bool) -> bool:
    for kind, row, names in event.changes(session, undo=undo):
        if kind in _OTHER_KINDS:
            continue
        if row is None:
            return False
        names -= _OTHER_FIELDS
        if isinstance(row, ComObject) and names <= COM_OBJECT_FLAGS:
            if names and not _never_a_sender(session, row):
                return False
        elif names:
            return False
    return True


def _feeds_nothing(session: Session, event: AddDevice) -> bool:
    """Whether the new device, which has no links yet, feeds no segment: the one numbered 0
    does on a main segment, any coupler on another."""
    if event.segment_id is None:
        return True
    segment = session.get(Segment, event.segment_id)
    return segment is not None and segment.number == 0 and event.address != 0


def _nothing_below(
    session: Session, area: int, line: int, number: int, own_id: int | None = None
) -> bool:
    """Whether the segment ``number`` of the line ``area.line`` (its own id, if it is there
    already) has no other segment below it, so that without devices it connects nothing. What
    is below the backbone hangs from it with or without a main line there."""
    if number != 0:
        return True
    others = (
        session.query(Segment.id)
        .join(Line, Line.id == Segment.line_id)
        .join(Area, Area.id == Line.area_id)
        .filter(Area.address == area)
    )
    if line != 0:
        others = others.filter(Line.address == line)
    if own_id is not None:
        others = others.filter(Segment.id != own_id)
    return others.first() is None
