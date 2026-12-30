"""How two states of a project differ, as the tools return it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.project_diff import (
        DetailRow,
        DiffEntry,
        DiffResult,
    )

_SECTIONS = (
    "devices",
    "group_addresses",
    "project",
    "group_ranges",
    "spaces",
    "functions",
    "topology",
    "trades",
)


def differences(result: DiffResult) -> dict[str, list[dict[str, Any]]]:
    """Two projects beside each other: every section, with ``current`` and ``other`` values."""
    return {
        section: [
            _entry(e, ("current", "other"), sides=True)
            for e in getattr(result, section)
        ]
        for section in _SECTIONS
    }


def changes(result: DiffResult) -> dict[str, list[dict[str, Any]]]:
    """What edits do to a project: the sections they change, with the values ``before`` and
    ``after`` them."""
    return {
        section: [_entry(e, ("before", "after"), sides=False) for e in entries]
        for section in _SECTIONS
        if (entries := getattr(result, section))
    }


def _entry(entry: DiffEntry, names: tuple[str, str], *, sides: bool) -> dict[str, Any]:
    def rows(section: str) -> list[dict[str, Any]]:
        return [
            _row(row, names, sides=sides)
            for row in entry.rows
            if row.section == section
        ]

    item: dict[str, Any] = {"key": entry.key, "kind": entry.kind}
    if sides:
        item["only_in"] = entry.only_in
        item["id"] = None if entry.element is None else entry.element[1]
        item["name"] = entry.name
    item["detail"] = entry.detail
    if entry.type:
        item["type"] = entry.type
    if group_addresses := rows("group_address"):
        item["group_addresses"] = group_addresses
    elif devices := rows("device"):
        item["devices"] = devices
    elif entry.rows:
        item["parameters"] = rows("parameter")
        item["group_objects"] = rows("group_object")
    return item


def _row(row: DetailRow, names: tuple[str, str], *, sides: bool) -> dict[str, Any]:
    first, second = names
    item: dict[str, Any] = {"label": row.label, "kind": row.kind}
    if sides:
        item["only_in"] = row.only_in
    if row.stored is None:
        return {**item, first: row.current, second: row.other}
    return {
        **item,
        first: row.stored[0],
        second: row.stored[1],
        f"{first}_text": row.current,
        f"{second}_text": row.other,
    }
