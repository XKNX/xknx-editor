"""What of a project an export to the ETS project store leaves out.

:mod:`.project_store_serialize` writes less than the ``.knxproj`` export does. This module counts
what a project has of the rest, for callers to tell the user. It only gives kinds and numbers, never
a key or a password. When the writer learns to write one of the kinds, remove it here.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from io import BytesIO
from typing import Any
from zipfile import ZipFile

from xknxeditor.proj.core.project_secrets import SECURE_ATTRIBUTES
from xknxeditor.proj.core.rich_text import parse_rich_text, plain_text
from xknxeditor.proj.core.schema_attributes import LOADED_IMAGE
from xknxeditor.proj.models import (
    UNDEFINED_STATUS,
    Area,
    Device,
    Installation,
    Line,
    Project,
    Segment,
    installation_hints,
)

#: The BCU key the store is always written with, as by a genuine store (verified against two
#: reference stores).
STORE_BCU_KEY = "3989547399"
# The key of an installation that has none of its own.
_FREE_BCU_KEY = "4294967295"
# What an installation without the attribute has as well.
_IP_ROUTING_DEFAULTS: Mapping[str, str] = {
    "IPRoutingMulticastAddress": "224.0.23.12",
    "IPRoutingBackboneKey": "",
}


class LeftOutGroup(StrEnum):
    """What the kinds belong to, in the order a list shows them."""

    DEVICES = "devices"
    TOPOLOGY = "topology"
    PROJECT = "project"


class LeftOutKind(StrEnum):
    """What the store lacks, in the order a list shows it. The comment says what is counted."""

    UNASSIGNED_DEVICES = "unassigned_devices"  # devices on no line, missing as a whole
    SERIAL_NUMBER = "serial_number"  # devices
    LOADED_STATE = "loaded_state"  # devices: last download and what is loaded
    SECURITY = "security"  # devices with keys or passwords of KNX Secure
    BUS_INTERFACES = "bus_interfaces"  # devices
    INSTALLATION_HINTS = "installation_hints"  # devices
    DEVICE_DETAILS = "device_details"  # devices: see _has_details
    TOPOLOGY_TEXTS = (
        "topology_texts"  # areas and lines: description, comment, segment name
    )
    DOMAIN_ADDRESS = "domain_address"  # segments
    LINE_GROUP_ADDRESSES = "line_group_addresses"  # lines: addresses always passed on
    BUS_ACCESS = "bus_access"  # lines
    IP_ROUTING = "ip_routing"  # 1: own multicast address or backbone key
    FUNCTIONS = "functions"
    TRADES = "trades"
    COMPLETION_STATUS = "completion_status"  # areas, lines, devices and spaces
    BCU_KEY = "bcu_key"  # 1: a key of the project's own
    POINT_TO_POINT = "point_to_point"  # links
    DEVICE_CERTIFICATES = "device_certificates"
    USER_FILES = "user_files"
    PROJECT_DETAILS = (
        "project_details"  # numbers, end date, tags, to-do and history entries
    )

    @property
    def group(self) -> LeftOutGroup:
        if self in _DEVICE_KINDS:
            return LeftOutGroup.DEVICES
        return (
            LeftOutGroup.TOPOLOGY if self in _TOPOLOGY_KINDS else LeftOutGroup.PROJECT
        )


_DEVICE_KINDS = frozenset(
    {
        LeftOutKind.UNASSIGNED_DEVICES,
        LeftOutKind.SERIAL_NUMBER,
        LeftOutKind.LOADED_STATE,
        LeftOutKind.SECURITY,
        LeftOutKind.BUS_INTERFACES,
        LeftOutKind.INSTALLATION_HINTS,
        LeftOutKind.DEVICE_DETAILS,
    }
)
_TOPOLOGY_KINDS = frozenset(
    {
        LeftOutKind.TOPOLOGY_TEXTS,
        LeftOutKind.DOMAIN_ADDRESS,
        LeftOutKind.LINE_GROUP_ADDRESSES,
        LeftOutKind.BUS_ACCESS,
        LeftOutKind.IP_ROUTING,
    }
)
#: The kinds a project has or has not: their count is always 1.
SINGLE_KINDS = frozenset({LeftOutKind.IP_ROUTING, LeftOutKind.BCU_KEY})


@dataclass(frozen=True)
class LeftOut:
    """One kind a project has and the store will not."""

    kind: LeftOutKind
    count: int


def left_out_of_store(
    project: Project,
    installation: Installation | None,
    clear: Callable[[str], str | None] | None = None,
) -> list[LeftOut]:
    """What ``project`` has and an export to the project store leaves out, in the order of
    :class:`LeftOutKind`; empty when nothing is lost. Changes nothing.

    ``clear`` gives a secret of a project with a password in the clear. It is only needed to tell
    the project's own BCU key from the default one; without it an encrypted one is not reported.
    """
    counts = _project_counts(project)
    if installation is not None:
        counts |= _device_counts(installation)
        counts |= _topology_counts(installation)
        counts |= _installation_counts(installation, clear)
    return [LeftOut(kind, counts[kind]) for kind in LeftOutKind if counts.get(kind)]


def unassigned_devices(installation: Installation) -> int:
    """The devices on no line: loose ones of the editor and the imported XML."""
    # Not at the top: the exporter imports much, and this is the only use of it here.
    from xknxeditor.proj.core.knxproj_export import loose_devices

    return len(loose_devices(installation)) + len(
        installation.unassigned_devices_xml or ()
    )


def _count(found: Iterable[object]) -> int:
    return sum(map(bool, found))


def _lines(installation: Installation) -> list[Line]:
    return [line for area in installation.areas for line in area.lines]


def _devices(installation: Installation) -> list[Device]:
    """The devices the store gets."""
    return [
        device
        for line in _lines(installation)
        for segment in line.segments
        for device in segment.devices
    ]


def _device_counts(installation: Installation) -> dict[LeftOutKind, int]:
    devices = _devices(installation)
    subtrees = [_subtrees(device.extra_subtrees) for device in devices]
    return {
        LeftOutKind.UNASSIGNED_DEVICES: unassigned_devices(installation),
        LeftOutKind.SERIAL_NUMBER: _count(d.serial_number for d in devices),
        LeftOutKind.LOADED_STATE: _count(map(_has_loaded_state, devices)),
        LeftOutKind.SECURITY: _count(map(_has_secrets, subtrees)),
        LeftOutKind.BUS_INTERFACES: _count(
            _children(found, "BusInterfaces") for found in subtrees
        ),
        LeftOutKind.INSTALLATION_HINTS: _count(
            _has_text(installation_hints(device)) for device in devices
        ),
        LeftOutKind.DEVICE_DETAILS: _count(map(_has_details, devices, subtrees)),
    }


def _topology_counts(installation: Installation) -> dict[LeftOutKind, int]:
    lines = _lines(installation)
    segments = [segment for line in lines for segment in line.segments]
    return {
        LeftOutKind.TOPOLOGY_TEXTS: _count(
            any(
                _has_text(part.description) or _has_text(part.comment) for part in parts
            )
            or _has_segment_name(parts)
            for parts in (
                *((area,) for area in installation.areas),
                *((line, *line.segments) for line in lines),
            )
        ),
        # 0 is no domain address.
        LeftOutKind.DOMAIN_ADDRESS: _count(s.domain_address for s in segments),
        LeftOutKind.LINE_GROUP_ADDRESSES: _count(
            any(
                part.additional_group_addresses.strip(", ")
                for part in (line, *line.segments)
            )
            for line in lines
        ),
        LeftOutKind.BUS_ACCESS: _count(
            any(segment.bus_access for segment in line.segments) for line in lines
        ),
    }


def _installation_counts(
    installation: Installation, clear: Callable[[str], str | None] | None
) -> dict[LeftOutKind, int]:
    attributes = installation.extra_attributes or {}
    key = attributes.get("BCUKey") or ""
    if key and clear is not None:
        key = clear(key) or ""
    return {
        LeftOutKind.IP_ROUTING: int(
            any(
                attributes.get(name, default) not in ("", default)
                for name, default in _IP_ROUTING_DEFAULTS.items()
            )
        ),
        LeftOutKind.FUNCTIONS: sum(len(s.functions) for s in installation.spaces),
        LeftOutKind.TRADES: len(installation.trades),
        LeftOutKind.COMPLETION_STATUS: _count(
            any(part.completion_status not in ("", UNDEFINED_STATUS) for part in parts)
            for parts in (
                *((area,) for area in installation.areas),
                *((line, *line.segments) for line in _lines(installation)),
                *((device,) for device in _devices(installation)),
                *((space,) for space in installation.spaces),
            )
        ),
        LeftOutKind.BCU_KEY: int(
            key.isdecimal() and key not in (_FREE_BCU_KEY, STORE_BCU_KEY)
        ),
        LeftOutKind.POINT_TO_POINT: _children(
            _subtrees({"P2PLinks": installation.p2p_links_xml}), "P2PLinks"
        ),
    }


def _project_counts(project: Project) -> dict[LeftOutKind, int]:
    attributes = project.extra_attributes or {}
    info = _subtrees(project.info_subtrees)
    return {
        LeftOutKind.DEVICE_CERTIFICATES: _children(info, "DeviceCertificates"),
        LeftOutKind.USER_FILES: len(_user_files(project)),
        LeftOutKind.PROJECT_DETAILS: _count(
            attributes.get(name)
            for name in ("ProjectNumber", "ContractNumber", "ProjectEnd")
        )
        + sum(
            _children(info, name) for name in ("Tags", "HistoryEntries", "ToDoItems")
        ),
    }


def _user_files(project: Project) -> set[str]:
    """The files of the project folder the store does not get, by path. The metadata can name one
    the project does not have."""
    listed = _subtrees(project.extra_subtrees).get("UserFiles")
    names = {
        f"UserFiles/{element.get('Filename')}"
        for element in (listed if listed is not None else ())
        if element.get("Filename")
    }
    if project.imported_project_files:
        with ZipFile(BytesIO(project.imported_project_files)) as archive:
            names.update(
                name
                for name in archive.namelist()
                # The data of device apps is written.
                if not name.startswith("AddinData/") and not name.endswith("/")
            )
    return names


def _has_segment_name(parts: Iterable[Area | Line | Segment]) -> bool:
    """Whether a segment of a line has a name: the store only has the line's."""
    return any(isinstance(part, Segment) and part.name for part in parts)


def _has_details(device: Device, subtrees: Mapping[str, ET.Element]) -> bool:
    """Whether a device has names of channels, settings for radio, or descriptions or comments of
    its additional addresses (of these the store has the name)."""
    return bool(
        _children(subtrees, "ChannelInstances")
        or _children(subtrees, "RfFastAckSlots")
        or (device.extra_attributes or {}).get("IsRFRetransmitter") in ("true", "1")
        or any(
            entry.description or entry.comment for entry in device.additional_addresses
        )
    )


def _has_loaded_state(device: Device) -> bool:
    return bool(
        device.last_download
        or device.individual_address_loaded
        or device.application_program_loaded
        or device.communication_part_loaded
        or device.medium_config_loaded
        or device.parameters_loaded
        or any((device.extra_attributes or {}).get(name) for name in LOADED_IMAGE)
    )


def _has_secrets(subtrees: Mapping[str, ET.Element]) -> bool:
    """Whether a device has a key or a password, its own or of one of its bus interfaces."""
    return any(
        element.get(name)
        for subtree in ("Security", "BusInterfaces")
        if subtree in subtrees
        for element in subtrees[subtree].iter()
        for name in SECURE_ATTRIBUTES
    )


def _has_text(value: str) -> bool:
    """Whether a text, plain or RTF, shows anything."""
    return bool(value) and bool(plain_text(parse_rich_text(value)).strip())


def _subtrees(stored: Mapping[str, Any] | None) -> dict[str, ET.Element]:
    """The stored XML, by name. What cannot be read is in no export."""
    parsed: dict[str, ET.Element] = {}
    for name, raw in (stored or {}).items():
        try:
            parsed[name] = ET.fromstring(raw)
        except ET.ParseError:
            continue
    return parsed


def _children(subtrees: Mapping[str, ET.Element], name: str) -> int:
    return len(subtrees[name]) if name in subtrees else 0
