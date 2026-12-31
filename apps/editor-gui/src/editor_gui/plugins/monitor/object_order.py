"""The order of the rows in the Monitor's Group Objects tab."""

from __future__ import annotations

from enum import IntEnum
from typing import TYPE_CHECKING, Any, NamedTuple

from xknxeditor.app.plugins.monitor.formatting import (
    ProjectIndex,
    dpt_numbers,
    value_order,
)
from xknxeditor.app.plugins.project.project_items import natural_key

if TYPE_CHECKING:
    from xknxeditor.app.plugins.monitor.service import LiveValue, MonitorService
    from xknxeditor.app.plugins.project.service import GroupAddressInfo


class ObjectColumn(IntEnum):
    """The columns by their position in the table."""

    ADDRESS = 0
    NAME = 1
    DPT = 2
    VALUE = 3
    KIND = 4
    TIME = 5


class Sorting(NamedTuple):
    column: ObjectColumn
    descending: bool = False


_BY_VALUE = (ObjectColumn.VALUE, ObjectColumn.KIND, ObjectColumn.TIME)


def shown_type(ga: GroupAddressInfo, index: ProjectIndex) -> tuple[str | None, bool]:
    """The type the values of ``ga`` are shown in, and whether it is that of its linked group
    objects."""
    if ga.datapoint_type:
        return ga.datapoint_type, False
    entry = index.group_addresses.get(ga.raw)
    return (entry.object_dpt, True) if entry is not None else (None, False)


class ObjectOrder:
    """Sorts the group addresses of the table, only when what it is sorted by changed."""

    def __init__(self, service: MonitorService) -> None:
        self._service = service
        self._gas: list[GroupAddressInfo] | None = None
        self._index: ProjectIndex | None = None
        self._sorting: Sorting | None = None
        self._version = -1
        self._rows: list[GroupAddressInfo] = []
        # For sorting by the latest values: the key of each address in latest_values, and the
        # value its place was found for last, with that place.
        self._value_keys: list[str] = []
        self._places: dict[str, tuple[LiveValue, Any]] = {}

    def rows(
        self,
        gas: list[GroupAddressInfo],
        index: ProjectIndex,
        sorting: Sorting | None,
        *,
        hold: bool = False,
    ) -> list[GroupAddressInfo]:
        """``gas`` in the order of ``sorting``, None for the one they have. Rows that are equal
        stay in it too. With ``hold`` new telegrams move no row."""
        if sorting is None:
            self._gas = None
            return gas
        changed = (
            gas is not self._gas or index is not self._index or sorting != self._sorting
        )
        by_value = sorting.column in _BY_VALUE
        if not changed and (
            hold or not by_value or self._version == self._service.values_version
        ):
            return self._rows
        if changed:
            self._gas, self._index, self._sorting = gas, index, sorting
            self._places = {}
            self._value_keys = (
                [self._service.value_key(ga.raw) for ga in gas] if by_value else []
            )
        if by_value:
            self._rows = self._sorted_by_value(gas, index, sorting)
        else:
            self._rows = _sorted_by_project(gas, index, sorting)
        return self._rows

    def _sorted_by_value(
        self, gas: list[GroupAddressInfo], index: ProjectIndex, sorting: Sorting
    ) -> list[GroupAddressInfo]:
        self._version, values = self._service.latest_values()
        places = self._places
        known: list[tuple[Any, GroupAddressInfo]] = []
        without: list[GroupAddressInfo] = []
        for ga, key in zip(gas, self._value_keys, strict=True):
            value = values.get(key)
            if value is None:
                without.append(ga)
                continue
            place = places.get(key)
            if place is None or place[0] is not value:
                place = places[key] = (
                    value,
                    _value_place(value, ga, index, sorting.column),
                )
            known.append((place[1], ga))
        known.sort(key=lambda row: row[0], reverse=sorting.descending)
        return [ga for _place, ga in known] + without


def _value_place(
    value: LiveValue, ga: GroupAddressInfo, index: ProjectIndex, column: ObjectColumn
) -> Any:
    if column is ObjectColumn.TIME:
        return value.timestamp.timestamp()
    if column is ObjectColumn.KIND:
        return value.service != "Write"
    return value_order(value.payload, shown_type(ga, index)[0], index.formats)


def _sorted_by_project(
    gas: list[GroupAddressInfo], index: ProjectIndex, sorting: Sorting
) -> list[GroupAddressInfo]:
    """By what the project says about them; those without a data type at the end."""
    descending = sorting.descending
    if sorting.column is ObjectColumn.ADDRESS:
        return sorted(gas, key=lambda ga: ga.raw, reverse=descending)
    if sorting.column is ObjectColumn.NAME:
        return sorted(gas, key=lambda ga: natural_key(ga.name), reverse=descending)
    typed: list[tuple[tuple[int, int], GroupAddressInfo]] = []
    without: list[GroupAddressInfo] = []
    for ga in gas:
        numbers = dpt_numbers(shown_type(ga, index)[0])
        if numbers is None:
            without.append(ga)
        else:
            main, sub = numbers
            typed.append(((main, -1 if sub is None else sub), ga))
    typed.sort(key=lambda row: row[0], reverse=descending)
    return [ga for _numbers, ga in typed] + without
