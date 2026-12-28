"""Which writes to a project can change its group addresses as the editor lists them.

The list holds each group address with its links, its groups and whether it is secured now, which
depends on much of the project (see :mod:`.ga_security`). Reading it again after every edit takes
long in a project with many group addresses, although most edits do not touch it. Every write
counts as a change of it, except for one that only writes the tables or columns named here: none
of them is read for the list. So a write that nobody thought of has the list read again.

Most of those that count change few group addresses: a link one, a new number one, and one is
created or deleted. Which entries of the list a write can change is told by
:func:`changed_addresses`, only these are read again. Here too every write that is not known has
all of them read.

Only writes of the open project itself are seen. What another program writes to the file (a second
editor that opened the project anyway) shows once all of them are read again, as after the next
step, which the history refuses then.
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
        "project_origins",
        "parameters",
        "spaces",
        "functions",
        "function_group_addresses",
        "trades",
        "trade_devices",
        "device_binary_data",
        "device_snapshots",
        "device_export_inputs",
        "device_loads",
        "running_downloads",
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

#: Tables the list depends on at most by the links and by what is secured, both of which it reads
#: each time.
READ_EACH_TIME = frozenset(
    {
        "areas",
        "lines",
        "segments",
        "devices",
        "device_additional_addresses",
        "com_objects",
        "com_object_links",
        # Written with a new, deleted or restored device.
        "module_instances",
        "device_addin_data",
        "product_data",
    }
)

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
_WRITTEN = re.compile(
    r'\s*(?:INSERT\s+INTO|DELETE\s+FROM|UPDATE)\s+(?!OR\b)"?(\w+)"?(?=\s|\(|$)',
    re.IGNORECASE,
)
# The write or removal of one group address, whose id is the last parameter.
_ONE_ADDRESS = re.compile(
    r"\s*(?:UPDATE\s+group_addresses\s+SET\s+[^()]*\s|DELETE\s+FROM\s+group_addresses\s+)"
    r"WHERE\s+group_addresses\.id\s*=\s*\?\s*",
    re.IGNORECASE,
)
# New group addresses, and a group that is new or gone: its addresses are written themselves when
# they come into it or leave it.
_NEW_OR_GONE = re.compile(
    r"\s*(?:INSERT\s+INTO\s+(?:group_addresses|group_ranges)\s*\([^()]*\)\s*VALUES\b(?:(?!\bCONFLICT\b).)*"
    r"|DELETE\s+FROM\s+group_ranges\s+WHERE\s+group_ranges\.id\s*=\s*\?\s*)",
    re.IGNORECASE | re.DOTALL,
)

#: Among the ids :func:`changed_addresses` gives: group addresses may be new or gone, whose ids
#: the write does not tell. No group address has this id.
NEW_OR_GONE = 0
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


def changed_addresses(
    statement: str, parameters: Any, executemany: bool
) -> set[int] | None:
    """The ids of the group addresses whose entries in the list a write that
    :func:`changes_addresses` can change, besides their links and whether they are secured
    (see :data:`READ_EACH_TIME`), with :data:`NEW_OR_GONE`; None when it can be any."""
    if (table := _WRITTEN.match(statement)) is not None and table[1] in READ_EACH_TIME:
        return set()
    if _NEW_OR_GONE.fullmatch(statement) is not None:
        return {NEW_OR_GONE}
    if _ONE_ADDRESS.fullmatch(statement) is None:
        return None
    return {row[-1] for row in (parameters if executemany else [parameters])}


class AddressWrites:
    """Counts the writes to a project's database that can change the list of its group
    addresses (see :func:`changes_addresses`), and the transactions taken back. ``objects`` counts
    the other writes to group objects, as of the flags that say whether one sends. ``changed`` are
    the ids of the group addresses changed since the list was read (see
    :func:`changed_addresses`), None when it can be any."""

    def __init__(self, engine: Engine) -> None:
        self.count = 0
        self.objects = 0
        self.links = 0
        self.changed: set[int] | None = None
        event.listen(engine, "before_cursor_execute", self._execute)
        event.listen(engine, "rollback", self._rollback)
        event.listen(engine, "rollback_savepoint", self._rollback)

    def _execute(
        self,
        _conn: Any,
        _cursor: Any,
        statement: str,
        parameters: Any,
        _context: Any,
        executemany: bool,
    ) -> None:
        if _READ.match(statement):
            return
        # device_links joins only these two tables. Changes to group addresses
        # themselves (including renames) leave the ids in the links alone.
        written = _WRITTEN.match(statement)
        if written is None or written[1].lower() in {"com_objects", "com_object_links"}:
            self.links += 1
        if not changes_addresses(statement):
            if written is not None and written[1] == "com_objects":
                self.objects += 1
            return
        self.count += 1
        if self.changed is not None:
            changed = changed_addresses(statement, parameters, executemany)
            if changed is None:
                self.changed = None
            else:
                self.changed |= changed

    def _rollback(self, *_args: Any) -> None:
        self.count += 1
        self.links += 1
        self.changed = None
