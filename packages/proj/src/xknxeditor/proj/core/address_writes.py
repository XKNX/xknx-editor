"""Which writes to a project can change its group addresses as the editor lists them.

The list holds each group address with its links, its groups and whether it is secured now, which
depends on much of the project (see :mod:`.ga_security`). Reading it again after every edit takes
long in a project with many group addresses, although most edits do not touch it. Every write
counts as a change of it, except for one that only writes the tables or columns named here: none
of them is read for the list. So a write that nobody thought of has the list read again.

Only writes of the open project itself are seen. What another program writes to the file (a second
editor that opened the project anyway) shows after the next write that counts.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Engine

#: Tables the list does not depend on.
UNRELATED_TABLES = frozenset(
    {
        "events",
        "project_times",
        "parameters",
        "spaces",
        "functions",
        "function_group_addresses",
        "trades",
        "trade_devices",
        "device_binary_data",
        "device_snapshots",
        "device_export_inputs",
    }
)

_TEXTS = frozenset({"name", "description", "comment", "completion_status"})

#: Columns the list does not depend on, of tables it does depend on.
UNRELATED_COLUMNS: dict[str, frozenset[str]] = {
    "projects": frozenset({"name", "comment", "completion_status", "last_used_puid"}),
    "areas": _TEXTS,
    "lines": _TEXTS,
    "segments": _TEXTS,
    "devices": _TEXTS
    | {
        "installation_hints",
        "space_id",
        "last_modified",
        "last_download",
        "loaded_revision",
        # What was downloaded. Secure commissioning is in ``extra_subtrees``.
        "individual_address_loaded",
        "application_program_loaded",
        "communication_part_loaded",
        "medium_config_loaded",
        "parameters_loaded",
        "filter_table_digest",
    },
    "com_objects": frozenset(
        {
            "read_flag",
            "write_flag",
            "communication_flag",
            "transmit_flag",
            "update_flag",
            "read_on_init_flag",
            "read_flag_override",
            "write_flag_override",
            "communication_flag_override",
            "transmit_flag_override",
            "update_flag_override",
            "read_on_init_flag_override",
            "text_override",
            "function_text_override",
            "description_override",
            "priority",
            "datapoint_type_override",
        }
    ),
}

# SQLAlchemy asks for the ``table_info`` to see whether a table exists; each step of the history
# begins with its BEGIN.
_READ = re.compile(
    r"\s*(?:SELECT|BEGIN|SAVEPOINT|RELEASE|PRAGMA\s+(?:\w+\.)?table_x?info)\b",
    re.IGNORECASE,
)
_ROWS = re.compile(r'\s*(?:INSERT\s+INTO|DELETE\s+FROM)\s+"?(\w+)"?', re.IGNORECASE)
_UPDATE = re.compile(
    r'\s*UPDATE\s+"?(\w+)"?\s+SET\s+(.*?)(?:\s+WHERE\s.*)?', re.IGNORECASE | re.DOTALL
)
_VALUE = re.compile(r'\s*"?(\w+)"?\s*=\s*\?\s*')


def changes_addresses(statement: str) -> bool:
    """Whether an SQL statement can change the list: any but a read and a write of only the
    tables and columns above."""
    if _READ.match(statement):
        return False
    if (rows := _ROWS.match(statement)) is not None:
        return rows[1] not in UNRELATED_TABLES
    if (update := _UPDATE.fullmatch(statement)) is None:
        return True
    table, values = update[1], update[2]
    if table in UNRELATED_TABLES:
        return False
    unrelated = UNRELATED_COLUMNS.get(table, frozenset[str]())
    columns = [_VALUE.fullmatch(value) for value in values.split(",")]
    return any(column is None or column[1] not in unrelated for column in columns)


class AddressWrites:
    """Counts the writes to a project's database that can change the list of its group
    addresses (see :func:`changes_addresses`), and the transactions taken back."""

    def __init__(self, engine: Engine) -> None:
        self.count = 0
        event.listen(engine, "before_cursor_execute", self._execute)
        event.listen(engine, "rollback", self._rollback)
        event.listen(engine, "rollback_savepoint", self._rollback)

    def _execute(self, _conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        if changes_addresses(statement):
            self.count += 1

    def _rollback(self, *_args: Any) -> None:
        self.count += 1
