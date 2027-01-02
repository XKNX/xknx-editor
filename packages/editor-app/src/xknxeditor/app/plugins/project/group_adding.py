"""What the "Add Main Groups", "Add Middle Groups", "Add Group Ranges" and "Add Group Addresses"
of every user interface do: how many more fit, which numbers and names the new ones get, and how
the step is called in the history. An adder gives out numbers as the tree was when it was made and
remembers what it added, so make a new one for every edit. What happens when one of several cannot
be added (keep the others or undo them), and the undo step, are up to the caller."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, NamedTuple

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.paste import (
    AddressPool,
    Allocation,
    group_base,
    place_range,
)

if TYPE_CHECKING:
    from xknxeditor.proj.core.service import GroupRangeInfo

# The most main groups (0 to 31) and middle groups of a main group (0 to 7).
_MAIN_GROUPS = 32
_MIDDLE_GROUPS = 8
# How many addresses a new Free style range at the top spans.
_FREE_RANGE_CAPACITY = 1024


class Numbering(NamedTuple):
    """Where the numbers of new elements start ("Generate Addresses")."""

    allocation: Allocation = Allocation.FILL_UP
    start_with: int = 0


class NoRoomToAdd(ValueError):
    """There is no free number or place for one more; the text is the reason to show."""

    def __init__(self) -> None:
        super().__init__(S.ADD_LIMIT_REACHED)


class AddedRange(NamedTuple):
    """A new group range of the Free style (``id`` None: no project is open)."""

    id: int | None
    start: int
    end: int


class AddedAddress(NamedTuple):
    """A new group address (``id`` None: no project is open)."""

    id: int | None
    address: int


def group_numbers(main: GroupRangeInfo | None) -> int:
    """How many numbers, from 0 on, there are for main groups (``main`` None) or for the middle
    groups of ``main``."""
    return _MAIN_GROUPS if main is None else _MIDDLE_GROUPS


def group_room(tree: list[GroupRangeInfo], main: GroupRangeInfo | None) -> int:
    """How many more main groups (``main`` None) or middle groups of ``main`` there can be."""
    return group_numbers(main) - len(_siblings(tree, main))


def default_group_name(main: GroupRangeInfo | None) -> str:
    """The name of a new main group (``main`` None) or middle group that is given none."""
    return S.GA_DEFAULT_MAIN_GROUP if main is None else S.GA_DEFAULT_MIDDLE_GROUP


def address_room(group: GroupRangeInfo) -> int:
    """How many more group addresses ``group`` holds."""
    return group.range_end - group.range_start + 1 - len(group.group_addresses)


def adding_target(parent: GroupRangeInfo | None) -> str:
    """What new elements are added to, as dialogs and the history name it (None: the top)."""
    if parent is None:
        return S.PANEL_GROUP_ADDRESSES
    return f"{parent.address} {parent.name}".strip()


def _siblings(
    tree: list[GroupRangeInfo], parent: GroupRangeInfo | None
) -> list[GroupRangeInfo]:
    return tree if parent is None else parent.children


class GroupAdder:
    """Adds main groups (``main`` None), or middle groups to ``main``. ``create`` makes one
    (parent id, name, number) and gives its id, None when it cannot."""

    def __init__(
        self,
        tree: list[GroupRangeInfo],
        main: GroupRangeInfo | None,
        numbering: Numbering,
        create: Callable[[int | None, str, int], int | None],
    ) -> None:
        self._main = main
        self._create = create
        if main is None:
            used = {node.range_start >> 11 for node in tree}
        else:
            used = {(node.range_start >> 8) & 7 for node in main.children}
        self._numbers = AddressPool(
            0,
            group_numbers(main) - 1,
            used,
            numbering.allocation,
            start_with=numbering.start_with,
            skip_zero=False,
        )

    def several(self, count: int) -> str:
        """The text for :func:`~xknxeditor.app.plugins.project.history.step_label`."""
        if self._main is None:
            return S.HISTORY_EV_ADDED_MAIN_GROUPS(count)
        return S.HISTORY_EV_ADDED_MIDDLE_GROUPS(count)

    def fits(self, count: int) -> bool:
        """Whether there are ``count`` free numbers from "Start with" on."""
        return self._numbers.room_from_start() >= count

    def add(self, name: str, number: int | None = None) -> int:
        """Add a group with the next number and return its id. ``number`` asks for that one: only
        for an adder that adds a single group, as the next ones do not know of it. Raises
        :class:`NoRoomToAdd` when none is free or the project cannot have the group."""
        if number is None:
            number = self._numbers.take()
        created = None
        if number is not None:
            parent_id = None if self._main is None else self._main.id
            created = self._create(
                parent_id, name.strip() or default_group_name(self._main), number
            )
        if created is None:
            raise NoRoomToAdd
        return created


def free_range_limits(parent: GroupRangeInfo | None) -> tuple[int, int]:
    """The first and the last address a new Free style range in ``parent`` (None: at the top)
    can have."""
    return (1, 0xFFFF) if parent is None else (parent.range_start, parent.range_end)


def default_capacity(parent: GroupRangeInfo | None) -> int:
    """How many addresses a new Free style range in ``parent`` spans when nothing else is asked
    for: 1024 at the top, a quarter of the parent in one."""
    if parent is None:
        return _FREE_RANGE_CAPACITY
    return max(1, (parent.range_end - parent.range_start) // 4)


class FreeRangeAdder:
    """Adds group ranges of the Free style at the top (``parent`` None) or in ``parent``.
    ``create`` makes one (parent id, name, first and last address) and gives its id; it raises
    ``ValueError`` when it cannot."""

    def __init__(
        self,
        tree: list[GroupRangeInfo],
        parent: GroupRangeInfo | None,
        numbering: Numbering,
        create: Callable[[int | None, str, int, int], int | None],
    ) -> None:
        self._parent = parent
        self._numbering = numbering
        self._create = create
        self._taken = [(n.range_start, n.range_end) for n in _siblings(tree, parent)]

    def _place(self, capacity: int, taken: list[tuple[int, int]]) -> int | None:
        return place_range(
            *free_range_limits(self._parent), taken, capacity, *self._numbering
        )

    def fits(self, capacities: Iterable[int]) -> bool:
        """Whether ranges that span ``capacities`` have a place from "Start with" on."""
        taken = list(self._taken)
        for capacity in capacities:
            start = self._place(capacity, taken)
            # Without room from there on it is the lowest place.
            if start is None or start < self._numbering.start_with:
                return False
            taken.append((start, start + capacity - 1))
        return True

    def add(self, name: str, capacity: int) -> AddedRange:
        """Add a range that spans ``capacity`` addresses. Raises ``ValueError`` with the reason
        when it cannot be, :class:`NoRoomToAdd` when it fits nowhere."""
        start = self._place(capacity, self._taken)
        if start is None:
            raise NoRoomToAdd
        end = start + capacity - 1
        created = self._create(
            None if self._parent is None else self._parent.id,
            name.strip() or S.GA_DEFAULT_GROUP_RANGE,
            start,
            end,
        )
        self._taken.append((start, end))
        return AddedRange(created, start, end)


def _used_addresses(tree: list[GroupRangeInfo]) -> set[int]:
    """Every address in use, in every group (Free style ranges may share them)."""
    used: set[int] = set()
    stack = list(tree)
    while stack:
        each = stack.pop()
        used.update(ga.address for ga in each.group_addresses)
        stack.extend(each.children)
    return used


def _start_base(group: GroupRangeInfo, style: GroupAddressStyle) -> int:
    """Where "Start with" counts from in ``group``."""
    if style is GroupAddressStyle.FREE:
        return 0
    return group_base(group.range_start, style)


def start_range(
    groups: Iterable[GroupRangeInfo], style: GroupAddressStyle
) -> tuple[int, int]:
    """The first and the last number "Start with" takes for new group addresses in ``groups``:
    within its group, in the Free style the address itself."""
    low, high = 0xFFFF, 0
    for group in groups:
        base = _start_base(group, style)
        # The group address 0 is reserved.
        low = min(low, max(group.range_start, 1) - base)
        high = max(high, group.range_end - base)
    return low, high


def _free_in(
    group: GroupRangeInfo,
    used: set[int],
    style: GroupAddressStyle,
    numbering: Numbering,
) -> AddressPool:
    """The free addresses of ``group``, given out as ``numbering`` says."""
    return AddressPool(
        group.range_start,
        group.range_end,
        used,
        numbering.allocation,
        start_with=numbering.start_with,
        base=_start_base(group, style),
    )


def group_addresses_fit(
    wanted: Iterable[tuple[GroupRangeInfo, int]],
    tree: list[GroupRangeInfo],
    style: GroupAddressStyle,
    numbering: Numbering,
) -> bool:
    """Whether every group has room from "Start with" on for all that is ``wanted`` in it (pairs
    of a group and a count, a group may come more than once). A dialog asks this before there is
    anything to create with, so it is not part of :class:`GroupAddressAdder`."""
    used = _used_addresses(tree)
    groups: dict[int, GroupRangeInfo] = {}
    counts: dict[int, int] = {}
    for group, count in wanted:
        groups[group.id] = group
        counts[group.id] = counts.get(group.id, 0) + count
    return all(
        _free_in(groups[id_], used, style, numbering).room_from_start() >= count
        for id_, count in counts.items()
    )


class GroupAddressAdder:
    """Adds group addresses to groups of ``tree``: "Start with" counts within the group, in the
    Free style it is the address itself. ``create`` makes one (group id, address, name) and gives
    its id; it raises ``ValueError`` when it cannot."""

    def __init__(
        self,
        tree: list[GroupRangeInfo],
        style: GroupAddressStyle,
        numbering: Numbering,
        create: Callable[[int, int, str], int | None],
    ) -> None:
        self._used = _used_addresses(tree)
        self._style = style
        self._numbering = numbering
        self._create = create

    def add(self, group: GroupRangeInfo, name: str) -> AddedAddress:
        """Add a group address to ``group``. Raises ``ValueError`` with the reason when it cannot
        be, :class:`NoRoomToAdd` when the group is full."""
        address = _free_in(group, self._used, self._style, self._numbering).take()
        if address is None:
            raise NoRoomToAdd
        created = self._create(
            group.id, address, name.strip() or S.GA_DEFAULT_GROUP_ADDRESS
        )
        self._used.add(address)
        return AddedAddress(created, address)
