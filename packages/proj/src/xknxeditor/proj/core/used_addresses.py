"""The group addresses in use, read once for many edits in a row.

Every group address created without a number gets the next free one. Reading all numbers in use
for each of them takes most of the time in a project with many group addresses, so they can be
kept while a step of many edits runs. Every write that may change which numbers are in use has
them read again, and so does everything taken back; only the creation of a group address, which
knows the number it adds, keeps them.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Engine

_READ = re.compile(r"\s*(?:SELECT|BEGIN|SAVEPOINT|RELEASE)\b", re.IGNORECASE)
_TABLES = re.compile(r"\b(?:group_addresses|group_ranges|installations)\b")
_UPDATE = re.compile(
    r"\s*UPDATE\s+group_addresses\s+SET\s+(.*?)\s+WHERE\s", re.IGNORECASE | re.DOTALL
)
_NUMBER = re.compile(r"\b(?:address|group_range_id)\b")


def changes_used_addresses(statement: str) -> bool:
    """Whether an SQL statement may change which group addresses an installation has."""
    if _READ.match(statement) or not _TABLES.search(statement):
        return False
    update = _UPDATE.match(statement)
    return update is None or _NUMBER.search(update[1]) is not None


class UsedAddresses:
    """The numbers of the group addresses in use, by the id of the installation. They are kept
    only while :meth:`keep` runs, and only as far as the project's own writes leave them."""

    def __init__(self, engine: Engine) -> None:
        self._used: dict[int, set[int]] = {}
        self._keeping = 0
        event.listen(engine, "before_cursor_execute", self._execute)
        event.listen(engine, "rollback", self._forget)
        event.listen(engine, "rollback_savepoint", self._forget)

    @contextmanager
    def keep(self) -> Generator[None]:
        """Keep the numbers that are read inside. Can be used inside itself."""
        self._keeping += 1
        try:
            yield
        finally:
            self._keeping -= 1
            if not self._keeping:
                self._used.clear()

    def get(self, installation_id: int, read: Callable[[], set[int]]) -> set[int]:
        """The numbers in use, from ``read`` unless they are kept. Not to be changed."""
        used = self._used.get(installation_id)
        if used is None:
            used = read()
            if self._keeping:
                self._used[installation_id] = used
        return used

    @contextmanager
    def adding(self, installation_id: int, address: int) -> Generator[None]:
        """Around the creation of the group address ``address`` and nothing else: the kept
        numbers stay, with this one. An exception has them read again."""
        used = self._used.get(installation_id)
        yield
        if used is not None:
            used.add(address)
            self._used[installation_id] = used

    def _execute(self, _conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        if self._used and changes_used_addresses(statement):
            self._used.clear()

    def _forget(self, *_args: Any) -> None:
        self._used.clear()
