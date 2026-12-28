"""A failed operation of the Operations panel as a bug report: what the issue form's fields get,
and the log lines the reporter pastes into it.

The link holds neither the project's name nor the device's own name; the log is not part of it
(it can be too long, and the reporter checks it before pasting it).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xknxeditor.app import feedback
from xknxeditor.app.i18n import in_english
from xknxeditor.app.plugins.logger.service import log_text
from xknxeditor.app.plugins.project.operation_text import operation_text

if TYPE_CHECKING:
    from xknxeditor.app.plugins.logger.service import LogService
    from xknxeditor.app.plugins.project.program_queue import QueueItem

NAME_REMOVED = "[name removed]"
# A letter or digit next to a name makes it part of a longer word, except in the scripts written
# without spaces (Chinese, Japanese).
_WORD = r"[^\W_\u2e80-\U0003ffff]"
# A name that can be part of an address, a version or a code ("1", "1.1.5", "101").
_NUMBER = re.compile(r"\d{1,3}([./]\d{1,5})*")


@dataclass(frozen=True)
class ProblemReport:
    """``url`` opens the bug report form with the operation's details filled in; ``log`` is the
    log from its start to its end, "" when the log has nothing of it."""

    url: str
    log: str


def without_names(text: str, names: Iterable[str]) -> str:
    """``text`` with each of ``names`` replaced where it stands as a word of its own. A single
    character or a short number stays: it is part of addresses and versions."""
    private = {
        n
        for n in (name.strip() for name in names)
        if len(n) > 1 and not _NUMBER.fullmatch(n)
    }
    if not private:
        return text
    # The longest first: a name can be part of another one.
    words = "|".join(re.escape(n) for n in sorted(private, key=len, reverse=True))
    return re.sub(rf"(?<!{_WORD})(?:{words})(?!{_WORD})", NAME_REMOVED, text)


def _old_friendly_name(name: str) -> str:
    """The ASCII spelling an earlier version stored: the whole name became ASCII when a
    character did not fit into ISO 8859-1."""
    return (
        unicodedata.normalize("NFKD", name)
        .encode("ascii", "ignore")
        .decode("ascii")
        .strip()[:30]
        .strip()
    )


def _connection(item: QueueItem, names: Iterable[str]) -> str:
    """The connection of ``item`` (its address and the interface's name) without a name the user
    gave: a full download writes the device's name, cut to what fits, into an IP interface. The
    address the user typed, shown for an interface without a name, is left out."""
    from xknxeditor.download.ip_config import friendly_name

    names = tuple(names)
    label = item.connection or ""
    start = re.match(r"\d+\.\d+\.\d+(?: |$)", label)
    address = start[0] if start else ""
    interface = label[len(address) :]
    if interface == item.typed_address:
        return address.strip()
    stored = {
        spelling
        for name in names
        for spelling in (
            friendly_name(name).rstrip(b"\0").decode("latin-1").strip(),
            _old_friendly_name(name),
        )
        if spelling
    }
    # A longer name with a private one in it is one the user gave too, e.g. before renaming it.
    if interface and (
        interface.strip() in stored or without_names(interface, names) != interface
    ):
        interface = NAME_REMOVED
    return address + interface


def report_fields(
    item: QueueItem, *, devices: str = "", names: Iterable[str] = ()
) -> dict[str, str]:
    """The bug report form's fields for the failed ``item``, by their id, without the ones that
    are not known. ``devices`` describes its product; ``names`` are left out of the texts."""
    names = tuple(names)
    # The operation in English, as the form's other values; the message as the editor showed it.
    with in_english():
        operation = (item.action and item.action.english) or operation_text(item)
    what = f"{operation} failed"
    if item.message:
        what += f":\n\n{without_names(item.message, names)}"
    fields = {
        "what-happened": what,
        "devices": devices,
        "connection": _connection(item, names),
    }
    return {field: text for field, text in fields.items() if text}


def operation_log(item: QueueItem, log: LogService) -> str:
    """The log lines from the start to the end of ``item`` ("" for one that never started)."""
    if item.started_at is None or item.ended_at is None:
        return ""
    # A datetime has whole microseconds: a record of the operation's last one is a fraction later.
    # Added to the timestamp: a datetime would forget which of the two hours it is in when
    # daylight saving time ends.
    end = item.ended_at.timestamp() + 1e-6
    return log_text(log.records_between(item.started_at.timestamp(), end))


def problem_report(
    item: QueueItem, fields: dict[str, str], log: LogService
) -> ProblemReport:
    return ProblemReport(feedback.bug_report_url(fields), operation_log(item, log))
