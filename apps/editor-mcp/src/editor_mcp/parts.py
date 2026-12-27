"""Reading a long list in parts: the ``offset`` and ``limit`` of the list tools."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from fastmcp.exceptions import ToolError


def check_part(offset: int, limit: int | None) -> None:
    """Refuse an ``offset`` or ``limit`` that names no part of a list."""
    if offset < 0 or (limit is not None and limit < 1):
        raise ToolError("offset must be 0 or more and limit 1 or more")


def part_of[R](rows: Sequence[R], offset: int, limit: int | None) -> Sequence[R]:
    """At most ``limit`` of ``rows`` from the ``offset``-th one on; without a limit all of them."""
    return rows[offset:] if limit is None else rows[offset : offset + limit]


def list_part[R](
    rows: Sequence[R],
    offset: int,
    limit: int | None,
    entry: Callable[[R], dict[str, Any]],
) -> dict[str, Any]:
    """The answer with a part of ``rows``: its ``items``, each made by ``entry``, their ``count``
    and the ``total`` of all rows."""
    items = [entry(row) for row in part_of(rows, offset, limit)]
    return {"items": items, "count": len(items), "total": len(rows)}
