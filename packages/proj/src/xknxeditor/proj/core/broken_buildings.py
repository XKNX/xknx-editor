"""What xknxproject stops at in the buildings of a ``.knxproj``: a function that refers to a group
address the project does not have, and a building part of a type that does not exist. The rest of
such a project is fine, so only the reference is left out, and the building part becomes a general
one; the import tells both (see :mod:`import_notes`)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

from xknxproject.loader.project_loader import (
    _GroupAddressLoader,  # pyright: ignore[reportPrivateUsage]
    _LocationLoader,  # pyright: ignore[reportPrivateUsage]
)
from xknxproject.models.models import XMLFunction, XMLGroupAddress, XMLSpace
from xknxproject.models.static import GroupAddressStyle, SpaceType

from xknxeditor.proj.core.import_notes import (
    MISSING_FUNCTION_ADDRESSES,
    UNKNOWN_SPACE_TYPES,
    ImportLoss,
)

logger = logging.getLogger(__name__)

_SPACE_TYPES = frozenset(space_type.value for space_type in SpaceType)


def _without_project(identifier: str) -> str:
    """The id without the part of the project and installation (``P-01D2-0_GA-1``: ``GA-1``)."""
    return identifier.split("_", 1)[-1]


@dataclass
class BrokenBuildings:
    """What was changed to read the buildings, in the order of the file."""

    # Each function, with its building part and the references left out.
    functions: list[str] = field(default_factory=list[str])
    # Each building part of an unknown type, with that type.
    spaces: list[str] = field(default_factory=list[str])

    def losses(self) -> list[ImportLoss]:
        return [
            ImportLoss(code, len(places), ", ".join(places))
            for code, places in (
                (MISSING_FUNCTION_ADDRESSES, self.functions),
                (UNKNOWN_SPACE_TYPES, self.spaces),
            )
            if places
        ]


def _known_function(
    function: ET.Element, space: str, addresses: set[str], broken: BrokenBuildings
) -> ET.Element:
    """``function`` of the building part ``space``, without its references to group addresses that
    are not in ``addresses``."""
    kept: list[ET.Element] = []
    missing: list[str] = []
    for child in function:
        if child.tag.endswith("GroupAddressRef"):
            # xknxproject needs an id with the project in front.
            _project, separator, ref_id = child.get("RefId", "").partition("_")
            if not separator or ref_id not in addresses:
                missing.append(ref_id or child.get("RefId") or child.get("Id") or "?")
                continue
        kept.append(child)
    if not missing:
        return function
    name = function.get("Name") or _without_project(function.get("Id", ""))
    place = " / ".join(filter(None, (space, name)))
    broken.functions.append(f"{place} ({', '.join(missing)})")
    logger.warning(
        "function %s refers to group addresses that are not in the project: %s",
        function.get("Id"),
        ", ".join(missing),
    )
    copy = ET.Element(function.tag, function.attrib)
    copy.extend(kept)
    return copy


def _known_space(
    space: ET.Element, addresses: set[str], broken: BrokenBuildings
) -> ET.Element:
    """``space`` as xknxproject can read it: itself, or a copy when something had to change. The
    building parts in it are not looked at."""
    attributes = space.attrib
    name = space.get("Name") or _without_project(space.get("Id", ""))
    space_type = space.get("Type")
    if space_type not in _SPACE_TYPES:
        broken.spaces.append(f"{name} ({space_type})" if space_type else name)
        logger.warning(
            "building part %s has the unknown type %r, imported as a general one",
            space.get("Id"),
            space_type,
        )
        attributes = attributes | {"Type": SpaceType.BUILDING_PART.value}
    children = [
        _known_function(child, name, addresses, broken)
        if child.tag.endswith("Function")
        else child
        for child in space
    ]
    if attributes is space.attrib and all(
        new is old for new, old in zip(children, space, strict=True)
    ):
        return space
    copy = ET.Element(space.tag, attributes)
    copy.extend(children)
    return copy


_patching = threading.Lock()


@contextmanager
def broken_buildings_read() -> Generator[BrokenBuildings]:
    """Let xknxproject read buildings with such places while the block runs; what was changed for
    that is in the result."""
    broken = BrokenBuildings()
    # xknxproject reads the group addresses before the buildings.
    addresses: set[str] = set()
    with _patching:
        load = _GroupAddressLoader.load
        parse = _LocationLoader.parse_space

        def load_address(
            group_address_element: ET.Element, group_address_style: GroupAddressStyle
        ) -> XMLGroupAddress:
            address = load(group_address_element, group_address_style)
            addresses.add(address.identifier)
            return address

        def parse_space(
            self: _LocationLoader, node: ET.Element, functions: list[XMLFunction]
        ) -> XMLSpace:
            return parse(self, _known_space(node, addresses, broken), functions)

        _GroupAddressLoader.load = staticmethod(load_address)
        _LocationLoader.parse_space = parse_space
        try:
            yield broken
        finally:
            _GroupAddressLoader.load = staticmethod(load)
            _LocationLoader.parse_space = parse
