"""The CSV lists the editor writes for a spreadsheet: the labels, Health and the filter table.

A double click opens such a file with the rules of the user's region, so the separator follows it."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable
from pathlib import Path

from xknxeditor.app.regional import regional_format
from xknxeditor.proj.core.whole_file import write_whole_text

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r", "\n")
_SIGNED_NUMBER = re.compile(r"[+-][0-9]+(?:[.,][0-9]+)?")


def separator() -> str:
    """What a spreadsheet separates the columns with in the user's region: a semicolon where the
    comma is the decimal sign, else a comma."""
    return ";" if regional_format().decimal == "," else ","


def safe_cell(text: str) -> str:
    """A cell that a spreadsheet will not run as a formula: a leading =, +, -, @, tab, carriage
    return or newline is prefixed with an apostrophe. A number with a sign stays as it is."""
    if text.startswith(_FORMULA_START) and not _SIGNED_NUMBER.fullmatch(text):
        return "'" + text
    return text


def csv_text(
    header: Iterable[str], rows: Iterable[Iterable[str]], delimiter: str | None = None
) -> str:
    """``header`` and ``rows`` as CSV text; ``delimiter`` None: the one of the user's region."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=delimiter or separator())
    writer.writerow([safe_cell(cell) for cell in header])
    writer.writerows([safe_cell(cell) for cell in row] for row in rows)
    return buffer.getvalue()


def write_csv(path: str | Path, text: str) -> None:
    """Write :func:`csv_text` to ``path`` as a whole, with a byte order mark: without it
    spreadsheets read umlauts wrong."""
    write_whole_text(path, text, encoding="utf-8-sig", newline="")
