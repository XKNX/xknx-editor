"""Tells whether a scan of a DALI line still names the right lamps.

The DALI window, the e64 Pro window and the MCP tools each keep their own scan. An installation
started by one of them gives the lamps new addresses, so the scans of the others are old then.
"""

from __future__ import annotations

import itertools
from collections.abc import Awaitable, Callable, Coroutine, Iterable
from typing import Any


class LampNumbers:
    """Counts per DALI line of a gateway how often its lamps may have got other numbers.

    A scan is good as long as :meth:`version` is what it was when the scan began. Shared by the
    windows and the MCP tools of one open project; used on the bus thread and the GUI thread.
    """

    def __init__(self) -> None:
        self._count = itertools.count(1)
        self._versions: dict[tuple[int, int], int] = {}
        self._own_types: dict[tuple[int, int], frozenset[int]] = {}
        # By gateway and line, None for all its lines.
        self._tables: dict[tuple[int, int | None], int] = {}
        self._downloads: dict[int, int] = {}

    def version(self, node_id: int, line: int) -> int:
        return self._versions.get((node_id, line), 0)

    def changed(self, node_id: int, line: int) -> int:
        """The lamps of the line may have other numbers from now on. Returns the new version."""
        version = self._versions[node_id, line] = next(self._count)
        return version

    def tables_version(self, node_id: int, line: int) -> int:
        """What a scan tells about the groups in the gateway is good as long as this is what it
        was when the scan began."""
        return max(
            self._tables.get((node_id, line), 0), self._tables.get((node_id, None), 0)
        )

    def tables_written(self, node_id: int, line: int | None = None) -> int:
        """The gateway may have other groups on the line, or on all its lines, from now on. The
        lamps keep their numbers, so groups can still be programmed. Returns the new version."""
        version = self._tables[node_id, line] = next(self._count)
        return version

    def downloads(self, node_id: int) -> int:
        """Another number after each download of the parameters."""
        return self._downloads.get(node_id, 0)

    def downloaded(self, node_id: int) -> None:
        """The parameters were loaded: the gateway has the tables of the project now."""
        self._downloads[node_id] = self.tables_written(node_id)

    def own_types(self, node_id: int, line: int) -> frozenset[int]:
        """The long addresses of the lamps for which the project's types count, not those a
        Gira gateway tells: it told the types of other lamps after new short addresses."""
        return self._own_types.get((node_id, line), frozenset())

    def keep_own_types(
        self, node_id: int, line: int, long_addresses: Iterable[int]
    ) -> None:
        self._own_types[node_id, line] = self.own_types(node_id, line).union(
            long_addresses
        )

    def renumbering[P, T](
        self, node_id: int, line: int, op: Callable[[P], Awaitable[T]]
    ) -> Callable[[P], Coroutine[Any, Any, T]]:
        """``op``, which may give the lamps other numbers. Scans made before it no longer count,
        also when ``op`` fails or is canceled midway; one that never starts changes nothing."""

        async def run(programmer: P) -> T:
            self.changed(node_id, line)
            return await op(programmer)

        return run

    def writing_tables[P, T](
        self, node_id: int, line: int, op: Callable[[P], Awaitable[T]]
    ) -> Callable[[P], Coroutine[Any, Any, T]]:
        """``op``, which writes the groups in the gateway, see :meth:`tables_written`. They may
        be written also when ``op`` fails; one that never starts changes nothing."""

        async def run(programmer: P) -> T:
            self.tables_written(node_id, line)
            return await op(programmer)

        return run

    def expecting[P, T](
        self,
        node_id: int,
        line: int,
        version: int,
        op: Callable[[P], Awaitable[T]],
        outdated: str = "",
    ) -> Callable[[P], Coroutine[Any, Any, T]]:
        """``op``, planned for the lamps' numbers of ``version``: refused when they may have
        changed while it waited in the queue, with the reason ``outdated``."""

        async def run(programmer: P) -> T:
            from xknxeditor.app.plugins.project.messages import S

            if self.version(node_id, line) != version:
                raise ValueError(outdated or S.DALI_SCAN_OUTDATED)
            return await op(programmer)

        return run
