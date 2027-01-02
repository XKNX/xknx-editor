"""The translated reasons a group address or a group is refused, for the windows and MCP."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.proj import GroupMoveRefusal
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga

if TYPE_CHECKING:
    from xknxeditor.proj import GroupAddressInUseError, GroupMoveError


class InvalidGroupAddressError(ValueError):
    """What was typed is no group address in the style of the project. Its text, which is for
    the user, tells the range allowed."""


_MOVE_REFUSALS: dict[GroupMoveRefusal, Callable[[], str]] = {
    GroupMoveRefusal.NO_FREE_ADDRESS: lambda: S.GA_MOVE_NO_FREE,
    GroupMoveRefusal.NO_FREE_GROUP: lambda: S.GROUP_MOVE_NO_FREE,
    GroupMoveRefusal.NO_ROOM: lambda: S.GROUP_MOVE_NO_ROOM,
    GroupMoveRefusal.INTO_ITSELF: lambda: S.GROUP_MOVE_INTO_ITSELF,
    GroupMoveRefusal.NUMBER_IN_USE: lambda: S.TOPOLOGY_ADDRESS_IN_USE,
    GroupMoveRefusal.ADDRESS_TAKEN: lambda: S.GROUP_MOVE_ADDRESS_TAKEN,
}


def group_move_error_text(error: GroupMoveError) -> str:
    """Why a group address or a group cannot be moved or renumbered. The window does not offer
    a group that holds no group addresses, so that reason stays as the core tells it."""
    text = _MOVE_REFUSALS.get(error.reason)
    return text().format(address=error.address) if text is not None else str(error)


def group_address_in_use_text(error: GroupAddressInUseError) -> str:
    """The address in use and the name of the group address that has it."""
    return S.TOPOLOGY_ADDRESS_IN_USE.format(
        address=f"{error.address} {error.name}".strip()
    )


def group_address_allowed(field: str, style: GroupAddressStyle) -> str:
    """Why what is typed in ``field`` is refused when it is no group address in ``style``: the
    range allowed."""
    return S.RANGE_ALLOWED.format(
        field=field, low=format_ga(1, style), high=format_ga(0xFFFF, style)
    )
