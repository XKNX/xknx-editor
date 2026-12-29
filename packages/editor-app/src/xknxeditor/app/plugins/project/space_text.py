"""The building part types as the Buildings view shows them: their names, their "Add" menu
items and dialog titles, the name a new one gets, and the translated reason a building part
cannot go somewhere."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.proj.core.function_roles import FUNCTION_POINTS
from xknxeditor.proj.core.space_rules import (
    BUILDING,
    BUILDING_PART,
    CABINET,
    CORRIDOR,
    FLOOR,
    ROOM,
    STAIRWAY,
    SpaceRuleError,
)

if TYPE_CHECKING:
    from xknxeditor.proj.core.service import (
        FunctionGroupAddressInfo,
        FunctionInfo,
        SpaceInfo,
        TradeInfo,
    )


# Each text is looked up only when needed: the Buildings tree asks for one per row and frame.
_SPACE_TYPE_NAMES: dict[str, Callable[[], str]] = {
    BUILDING: lambda: S.SPACES_TYPE_BUILDING,
    BUILDING_PART: lambda: S.SPACES_TYPE_BUILDINGPART,
    FLOOR: lambda: S.SPACES_TYPE_FLOOR,
    STAIRWAY: lambda: S.SPACES_TYPE_STAIRWAY,
    ROOM: lambda: S.SPACES_TYPE_ROOM,
    CORRIDOR: lambda: S.SPACES_TYPE_CORRIDOR,
    CABINET: lambda: S.SPACES_TYPE_DISTRIBUTION,
}


def space_type_name(space_type: str) -> str:
    """The name of a type ("Floor"), translated; an unknown type as it is."""
    name = _SPACE_TYPE_NAMES.get(space_type)
    return name() if name is not None else space_type


def space_label(space: SpaceInfo) -> str:
    """A space as the tree lists it: its name, then its number in brackets."""
    label = space.name or space_type_name(space.space_type) or "?"
    if space.number:
        label = f"{label} ({space.number})"
    return label


def device_place(spaces: Iterable[SpaceInfo], node_id: int) -> str:
    """The way to the space a device is in ("House / Ground Floor / Kitchen"); "" when it is in
    none."""
    for space in spaces:
        if any(device.id == node_id for device in space.devices):
            return space_label(space)
        if below := device_place(space.children, node_id):
            return f"{space_label(space)} / {below}"
    return ""


def trade_label(trade: TradeInfo) -> str:
    """A trade as the tree lists it: its number, then its name."""
    return f"{trade.number} {trade.name}".strip() or S.TRADES_DEFAULT


def function_label(function: FunctionInfo) -> str:
    """The name of a function, else what it is used for or its type."""
    return function.name or function.usage_text or function.function_type


def function_text(function: FunctionInfo) -> str:
    """A function as the tree lists it: its name, then its type in brackets."""
    return (
        f"ƒ {function_label(function)}  [{function_type_label(function.function_type)}]"
    )


def with_role_name(text: str, role: str) -> str:
    """A group address of a function that ends with its ``role`` as the project stores it
    ("1/1/1 (InfoOnOff)"), with the name of the role instead."""
    stored = f" ({role})"
    if not role or not text.endswith(stored):
        return text
    return f"{text.removesuffix(stored)} ({S.FUNCTION_ROLE(role)})"


def function_roles_of(function_type: str) -> list[tuple[str, str]]:
    """The roles a group address can have in a function of this type, each with its name."""
    return [
        (role, S.FUNCTION_ROLE(role))
        for role, _dpt in FUNCTION_POINTS.get(function_type, ())
    ]


def function_link_text(ref: FunctionGroupAddressInfo) -> str:
    """A group address of a function as the tree lists it: its address, name and what it is
    for."""
    role = f"  ({S.FUNCTION_ROLE(ref.role)})" if ref.role else ""
    return f"{ref.text}  {ref.name}".strip() + role


def add_item_text(space_type: str) -> str:
    """The "Add" submenu item of a type ("Floors…")."""
    return {
        BUILDING: S.SPACES_ADD_BUILDINGS,
        BUILDING_PART: S.SPACES_ADD_BUILDING_PARTS,
        FLOOR: S.SPACES_ADD_FLOORS,
        STAIRWAY: S.SPACES_ADD_STAIRWAYS,
        ROOM: S.SPACES_ADD_ROOMS,
        CORRIDOR: S.SPACES_ADD_CORRIDORS,
        CABINET: S.SPACES_ADD_CABINETS,
    }[space_type]


def add_title(space_type: str) -> str:
    """The title of the dialog that adds building parts of a type ("Add Floors")."""
    return {
        BUILDING: S.SPACES_TITLE_BUILDINGS,
        BUILDING_PART: S.SPACES_TITLE_BUILDING_PARTS,
        FLOOR: S.SPACES_TITLE_FLOORS,
        STAIRWAY: S.SPACES_TITLE_STAIRWAYS,
        ROOM: S.SPACES_TITLE_ROOMS,
        CORRIDOR: S.SPACES_TITLE_CORRIDORS,
        CABINET: S.SPACES_TITLE_CABINETS,
    }[space_type]


# The type a new function starts with: a switchable light.
DEFAULT_FUNCTION_TYPE = "FT-1"


# In the order of knx_master.xml.
_FUNCTION_TYPE_LABELS: dict[str, Callable[[], str]] = {
    "FT-0": lambda: S.SPACES_FN_TYPE_CUSTOM,
    "FT-1": lambda: S.SPACES_FN_TYPE_SWITCH,
    "FT-6": lambda: S.SPACES_FN_TYPE_DIM,
    "FT-7": lambda: S.SPACES_FN_TYPE_SUN_PROTECTION,
    "FT-8": lambda: S.SPACES_FN_TYPE_HEATING_SWITCHING,
    "FT-9": lambda: S.SPACES_FN_TYPE_HEATING_CONTINUOUS,
    "FT-10": lambda: S.SPACES_FN_TYPE_SOCKET,
}


def function_type_presets() -> list[tuple[str, str]]:
    """(label, KNX FunctionType code) for the type picker: every current (non-deprecated) type
    of knx_master.xml, in its order; role stays free text since group addresses are accepted
    without one."""
    return [(label(), code) for code, label in _FUNCTION_TYPE_LABELS.items()]


def function_type_label(code: str) -> str:
    """The text of a function type (a KNX FunctionType code)."""
    label = _FUNCTION_TYPE_LABELS.get(code)
    if label is not None:
        return label()
    return code or S.SPACES_FN_TYPE_CUSTOM


def default_function_name(code: str) -> str:
    """The name a new function of a type gets when none is entered: its type's, "New
    function" for a custom one."""
    if code and code != "FT-0":
        return function_type_label(code)
    return S.SPACES_DEFAULT_FUNCTION


def default_name(space_type: str) -> str:
    """The name a new building part of a type gets when none is entered ("New floor")."""
    return {
        BUILDING: S.SPACES_DEFAULT_BUILDING,
        BUILDING_PART: S.SPACES_DEFAULT_BUILDING_PART,
        FLOOR: S.SPACES_DEFAULT_FLOOR,
        STAIRWAY: S.SPACES_DEFAULT_STAIRWAY,
        ROOM: S.SPACES_DEFAULT_ROOM,
        CORRIDOR: S.SPACES_DEFAULT_CORRIDOR,
        CABINET: S.SPACES_DEFAULT_CABINET,
    }.get(space_type, space_type)


def space_error_text(error: SpaceRuleError) -> str:
    """The reason of ``error`` in the language shown."""
    return {
        "type_not_here": S.SPACE_ERROR_TYPE_NOT_HERE,
        "cabinet_not_here": S.SPACE_ERROR_CABINET_NOT_HERE,
        "target_is_child": S.SPACE_ERROR_TARGET_IS_CHILD,
        "no_devices": S.SPACE_ERROR_NO_DEVICES,
    }.get(error.reason, str(error))
