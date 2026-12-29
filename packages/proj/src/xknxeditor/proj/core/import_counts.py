"""How many devices, group addresses, links, building parts and functions a ``.knxproj`` has, to
compare them with those stored after its import: whatever the import leaves out without a note of
its own shows there."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from xknxeditor.proj.core.import_notes import DIFFERENT_COUNTS, ImportLoss
from xknxeditor.proj.models import (
    ComObjectLink,
    Device,
    Function,
    GroupAddress,
    Space,
)

DEVICES = "devices"
GROUP_ADDRESSES = "group_addresses"
LINKS = "links"
BUILDING_PARTS = "building_parts"
FUNCTIONS = "functions"

_STORED = {
    DEVICES: Device,
    GROUP_ADDRESSES: GroupAddress,
    LINKS: ComObjectLink,
    BUILDING_PARTS: Space,
    FUNCTIONS: Function,
}


def _inside(parents: Iterable[ET.Element], tag: str) -> Iterator[ET.Element]:
    return (element for parent in parents for element in parent.iter(tag))


def links_of_device(device: ET.Element) -> int:
    """The links to group addresses of a ``<DeviceInstance>``. Those of a module the device no
    longer has do not count: ETS can keep such group objects, but they are no part of the device."""
    ns = device.tag.removesuffix("DeviceInstance")
    refs = device.find(f"{ns}ComObjectInstanceRefs")
    if refs is None:
        return 0
    modules = tuple(
        f"{module.get('Id')}_" for module in device.iter(f"{ns}ModuleInstance")
    )
    count = 0
    for ref in refs:
        ref_id = ref.get("RefId", "")
        if ref_id.startswith("MD-") and not ref_id.startswith(modules):
            continue
        count += len(ref.get("Links", "").split())
        # Up to project/14 each link is an element of its own.
        for connectors in ref.iterfind(f"{ns}Connectors"):
            count += sum(
                link.tag in (f"{ns}Send", f"{ns}Receive") for link in connectors
            )
    return count


def count_in_file(root: ET.Element) -> dict[str, int]:
    """The number of each kind in the installations of a ``0.xml``."""
    ns = root.tag.removesuffix("KNX")
    installation = f"{ns}Project/{ns}Installations/{ns}Installation"
    topology = root.findall(f"{installation}/{ns}Topology")
    # ``Buildings`` with ``BuildingPart`` up to project/13.
    buildings = [
        *root.iterfind(f"{installation}/{ns}Locations"),
        *root.iterfind(f"{installation}/{ns}Buildings"),
    ]
    devices = list(_inside(topology, f"{ns}DeviceInstance"))
    # Not the ``GroupAddress`` elements of the lines, which are filter entries of the couplers.
    addresses = root.iterfind(f"{installation}/{ns}GroupAddresses")
    return {
        DEVICES: len(devices),
        GROUP_ADDRESSES: sum(1 for _ in _inside(addresses, f"{ns}GroupAddress")),
        LINKS: sum(map(links_of_device, devices)),
        BUILDING_PARTS: sum(
            1
            for name in ("Space", "BuildingPart")
            for _ in _inside(buildings, f"{ns}{name}")
        ),
        FUNCTIONS: sum(1 for _ in _inside(buildings, f"{ns}Function")),
    }


def count_stored(session: Session) -> dict[str, int]:
    """The number of each kind in the project ``session`` has open."""
    return {
        kind: session.scalar(select(func.count()).select_from(model)) or 0
        for kind, model in _STORED.items()
    }


@dataclass(frozen=True, slots=True)
class CountDifference:
    """A kind of which the project has another number than the file."""

    kind: str
    in_file: int
    stored: int

    def loss(self) -> ImportLoss:
        return ImportLoss(
            DIFFERENT_COUNTS,
            abs(self.in_file - self.stored),
            f"{self.kind} {self.in_file} {self.stored}",
        )

    @classmethod
    def parse(cls, detail: str) -> CountDifference | None:
        """The difference with ``detail`` in its note; None if it is none."""
        match detail.split():
            case [kind, in_file, stored] if in_file.isdecimal() and stored.isdecimal():
                return cls(kind, int(in_file), int(stored))
            case _:
                return None


def unexplained(
    in_file: Mapping[str, int], stored: Mapping[str, int], explained: Mapping[str, int]
) -> list[ImportLoss]:
    """A note for each kind of which more or fewer than ``explained`` (what other notes say is
    missing) are not stored."""
    return [
        CountDifference(kind, count, stored[kind]).loss()
        for kind, count in in_file.items()
        if count - explained.get(kind, 0) != stored[kind]
    ]
